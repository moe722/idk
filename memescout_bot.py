#!/usr/bin/env python3
"""
Meme Scout 24/7: the same engine as the Meme Scout app, for a computer that stays on.

  python3 memescout_bot.py run              paper trading (default, safe)
  python3 memescout_bot.py run --live       real trading from the bot wallet (asks for password)
  python3 memescout_bot.py wallet create    make an encrypted bot wallet
  python3 memescout_bot.py wallet address   show the deposit address
  python3 memescout_bot.py wallet backup    show the backup key (keep it secret)
  python3 memescout_bot.py withdraw 0.5     send SOL to your withdraw_to address (blank = all)
  python3 memescout_bot.py backtest         replay recorded tokens, find better settings
  python3 memescout_bot.py status           print balance and open positions

Paper mode needs only Python 3.9+. Live mode also needs:  pip install cryptography
Settings live in config.json (made on first run). State lives in state.json.

Telegram (optional): set telegram_token and telegram_chat in config.json. Then you get
alerts on your phone and can send the bot: /status  /positions  /stop  /start  /sellall
Dashboard: http://127.0.0.1:8787/?k=<dashboard_key from config.json>
"""
import base64, getpass, hashlib, json, math, os, random, secrets, struct, sys, threading, time
import urllib.parse, urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH, STATE_PATH, KEY_PATH = (os.path.join(HERE, n) for n in ("config.json", "state.json", "botwallet.key"))
WSOL = "So11111111111111111111111111111111111111112"
TOKEN_PROG, T22_PROG = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
B58A = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
FEATS = ["Liquidity", "Turnover", "Activity", "Buy pressure", "5m momentum", "1h momentum", "Pair age",
         "Market cap", "Socials", "RugCheck risk", "Top-10 share", "Liquidity locked"]

# ───────────── settings (same names and safety ranges as the app) ─────────────
# key: (default, min, max, ai_may_tune)
SCHEMA = {
    "start_balance": (50, 1, 1e5, 0), "trade_size": (5, .5, 1e4, 0), "max_open": (3, 1, 20, 0),
    "daily_loss": (15, 1, 1e5, 0), "cooldown_min": (10, 0, 600, 0), "sim_fee": (1.5, 0, 20, 0),
    "stop_loss": (-25, -60, -5, 1), "tp1": (50, 10, 300, 1), "tp1_frac": (50, 10, 90, 1), "tp2": (100, 20, 1000, 1),
    "trail_on": (True,), "trail_start": (30, 5, 300, 1), "trail_pct": (20, 5, 60, 1), "max_hold": (120, 10, 1440, 1),
    "strict": (True,), "need_mint_off": (True,), "need_freeze_off": (True,), "min_lp_locked": (90, 0, 100, 0),
    "max_top10": (30, 1, 100, 0), "max_single": (10, 1, 100, 0), "max_insider": (15, 0, 100, 0),
    "max_rc_score": (1000, 0, 1e5, 0), "block_danger": (True,), "max_warn": (3, 0, 50, 0),
    "honey_buys": (30, 1, 1e4, 0), "honey_ratio": (5, 0, 100, 0), "rug_liq_drop": (40, 5, 95, 0), "rug_price_drop": (50, 5, 95, 0),
    "min_liq": (10000, 0, 1e9, 0), "max_liq": (500000, 0, 1e10, 0), "min_fdv": (20000, 0, 1e10, 0), "max_fdv": (5e6, 0, 1e12, 0),
    "min_age": (5, 0, 1e4, 0), "max_age": (1440, 1, 1e5, 0), "min_vol_h1": (5000, 0, 1e10, 0), "min_tx_h1": (50, 0, 1e7, 0),
    "max_pump_5m": (40, 5, 500, 1), "need_socials": (True,), "blacklist": ("",),
    "min_score": (65, 30, 95, 1), "w_liq": (25, 0, 50, 1), "w_turn": (20, 0, 50, 1), "w_act": (20, 0, 50, 1),
    "w_ratio": (20, 0, 50, 1), "w_mom": (15, 0, 50, 1),
    "autopilot": (True,), "ai_local": (True,), "ai_local_weight": (40, 0, 80, 0), "min_samples": (25, 5, 500, 0),
    "shadow_on": (True,), "shadow_max": (80, 10, 200, 0), "auto_tune": (True,), "tune_every": (30, 5, 1440, 0),
    "target_win": (45, 20, 80, 0), "pause_losses": (3, 1, 20, 0), "pause_min": (30, 5, 1440, 0),
    "live_max_trade": (5, .5, 1000, 0), "live_daily_loss": (10, 1, 1e5, 0), "slippage_bps": (500, 50, 3000, 0),
    "sol_reserve": (.02, .005, 1, 0), "rpc_url": ("https://api.mainnet-beta.solana.com",), "jup_key": ("",),
    "withdraw_to": ("",), "telegram_token": ("",), "telegram_chat": ("",),
    "alert_buys": (True,), "alert_sells": (True,), "alert_rugs": (True,),
    "poll": (30, 10, 600, 0), "per_cycle": (8, 1, 30, 0), "dashboard_port": (8787, 0, 65535, 0),
    "dashboard_public": (False,), "dashboard_key": ("",),
}
RPC_OK = ("https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com", "https://mainnet.helius-rpc.com")


def load_cfg():
    raw = {}
    if os.path.exists(CFG_PATH):
        with open(CFG_PATH) as f:
            raw = json.load(f)
    cfg, fixed = {}, []
    for k, spec in SCHEMA.items():
        d = spec[0]
        v = raw.get(k, d)
        if isinstance(d, bool):
            v = v if isinstance(v, bool) else d
        elif isinstance(d, (int, float)):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                v = d
            v = min(spec[2], max(spec[1], v))
        else:
            v = str(v)[:4000]
        if k in raw and raw[k] != v:
            fixed.append(k)
        cfg[k] = v
    if not cfg["rpc_url"].rstrip("/").split("?")[0] in RPC_OK:
        fixed.append("rpc_url"); cfg["rpc_url"] = SCHEMA["rpc_url"][0]
    if cfg["withdraw_to"] and not is_addr(cfg["withdraw_to"]):
        fixed.append("withdraw_to"); cfg["withdraw_to"] = ""
    if not cfg["dashboard_key"]:
        cfg["dashboard_key"] = secrets.token_urlsafe(18)
    save_json(CFG_PATH, cfg)
    if fixed:
        log(f"Settings reset to safe values: {', '.join(fixed)}")
    return cfg


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def log(m):
    print(f"[{datetime.now():%m-%d %H:%M:%S}] {m}", flush=True)


def fin(v, d=0.0):
    try:
        v = float(v)
        return v if math.isfinite(v) else d
    except (TypeError, ValueError):
        return d


def clamp(v, a, b):
    return min(b, max(a, v))


def r1(v):
    return round(v, 1)


def usd(v):
    return ("-$" if v < 0 else "$") + f"{abs(v):.2f}"


# ───────────── base58 / encodings ─────────────
def b58e(b: bytes) -> str:
    n, s = int.from_bytes(b, "big"), ""
    while n:
        n, r = divmod(n, 58); s = B58A[r] + s
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + s


def b58d(s: str) -> bytes:
    n = 0
    for c in s:
        i = B58A.find(c)
        if i < 0:
            raise ValueError("bad base58")
        n = n * 58 + i
    b = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\0" * (len(s) - len(s.lstrip("1"))) + b


def is_addr(s):
    try:
        return isinstance(s, str) and 32 <= len(s) <= 44 and len(b58d(s)) == 32
    except ValueError:
        return False


def cu_read(b, o):
    v = s = i = 0
    while True:
        x = b[o + i]; i += 1; v |= (x & 127) << s
        if not x & 128:
            return v, i
        s += 7


def cu_write(v):
    out = b""
    while True:
        x = v & 127; v >>= 7
        if v:
            out += bytes([x | 128])
        else:
            return out + bytes([x])


# ───────────── HTTP ─────────────
def http_json(url, body=None, headers=None, timeout=20):
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": "MemeScout/3", "Accept": "application/json", **(headers or {})}
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace")[:300]
        try:
            j = json.loads(txt); d = j.get("error") or j.get("errorMessage") or j.get("description") or j.get("message")
        except Exception:
            d = None
        raise RuntimeError(f"HTTP {e.code}" + (f": {str(d)[:140]}" if d else "")) from None


# ───────────── bot wallet (encrypted key file) ─────────────
def _need_crypto():
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt  # noqa
    except ImportError:
        sys.exit("Live mode and wallets need the cryptography package:  pip install cryptography")


def _kdf(password, salt):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode())


class BotWallet:
    def __init__(self, seed: bytes):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization as ser
        self._k = Ed25519PrivateKey.from_private_bytes(seed)
        self.pub = self._k.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)
        self.addr = b58e(self.pub)

    def sign(self, msg: bytes) -> bytes:
        return self._k.sign(msg)

    @staticmethod
    def create(password):
        _need_crypto()
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if os.path.exists(KEY_PATH):
            sys.exit("A bot wallet already exists (botwallet.key). Move it away first if you really want a new one.")
        seed, salt, nonce = os.urandom(32), os.urandom(16), os.urandom(12)
        ct = AESGCM(_kdf(password, salt)).encrypt(nonce, seed, b"memescout")
        w = BotWallet(seed)
        save_json(KEY_PATH, {"v": 1, "addr": w.addr, "salt": salt.hex(), "nonce": nonce.hex(), "ct": ct.hex()})
        return w

    @staticmethod
    def open(password):
        _need_crypto()
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if not os.path.exists(KEY_PATH):
            sys.exit("No bot wallet yet. Run:  python3 memescout_bot.py wallet create")
        with open(KEY_PATH) as f:
            d = json.load(f)
        try:
            seed = AESGCM(_kdf(password, bytes.fromhex(d["salt"]))).decrypt(bytes.fromhex(d["nonce"]), bytes.fromhex(d["ct"]), b"memescout")
        except Exception:
            sys.exit("Wrong password.")
        w = BotWallet(seed)
        if w.addr != d["addr"]:
            sys.exit("Key check failed: the wallet file looks damaged.")
        w._seed = seed
        return w


# ───────────── the engine ─────────────
class Engine:
    def __init__(self, cfg, live=False, wallet=None):
        self.C, self.live, self.W = cfg, live, wallet
        self.lock = threading.RLock()
        self.running, self.halted = True, False
        self.sol_usd, self.sol_t = 0.0, 0
        self.S = self.load_state()

    # ---- state ----
    def fresh(self):
        return {"cash": self.C["start_balance"], "pos": {}, "trades": [], "closed": [], "seen": [], "day": "", "day_pnl": 0.0,
                "cooldown": 0, "paused_until": 0, "loss_streak": 0, "n": {"scanned": 0, "filter": 0, "rug": 0, "score": 0, "bought": 0, "rug_exit": 0},
                "model": {"w": [0.0] * len(FEATS), "b": 0.0, "n": 0, "recent": []}, "shadow": [], "buckets": {}, "lessons": 0,
                "tape": [], "ai_log": [], "last_tune": time.time(), "first_trade": 0, "live_start_usd": 0}

    def load_state(self):
        st = self.fresh()
        if os.path.exists(STATE_PATH):
            try:
                with open(STATE_PATH) as f:
                    saved = json.load(f)
                for k, v in saved.items():
                    if k in st and type(v) is type(st[k]):
                        st[k] = v
                if len(st["model"].get("w", [])) != len(FEATS):
                    st["model"] = self.fresh()["model"]
                st["pos"] = {m: p for m, p in st["pos"].items() if is_addr(m) and fin(p.get("entry")) > 0}
            except Exception as e:
                log(f"state.json unreadable ({e}); starting fresh")
        return st

    def save(self):
        with self.lock:
            save_json(STATE_PATH, self.S)

    # ---- alerts / telegram ----
    def alert(self, kind, text):
        log(text)
        if kind == "buy" and not self.C["alert_buys"] or kind == "sell" and not self.C["alert_sells"] or kind in ("rug", "err") and not self.C["alert_rugs"]:
            return
        self.tg(text)

    def tg(self, text):
        t, c = self.C["telegram_token"], self.C["telegram_chat"]
        if not t or not c:
            return
        try:
            http_json(f"https://api.telegram.org/bot{t}/sendMessage", {"chat_id": c, "text": "Meme Scout · " + str(text)[:3500], "disable_web_page_preview": True})
        except Exception as e:
            log(f"Telegram error: {e}")

    # ---- market data ----
    def market(self, mints):
        res, ok = {}, True
        for i in range(0, len(mints), 30):
            try:
                d = http_json("https://api.dexscreener.com/latest/dex/tokens/" + ",".join(mints[i:i + 30]))
                for p in d.get("pairs") or []:
                    if p.get("chainId") != "solana":
                        continue
                    m = (p.get("baseToken") or {}).get("address")
                    if is_addr(m) and (m not in res or fin((p.get("liquidity") or {}).get("usd")) > fin((res[m].get("liquidity") or {}).get("usd"))):
                        res[m] = p
            except Exception as e:
                ok = False; log(f"market data error: {e}")
        return res, ok

    def sol_price(self):
        if time.time() - self.sol_t < 60 and self.sol_usd:
            return self.sol_usd
        res, _ = self.market([WSOL])
        v = fin((res.get(WSOL) or {}).get("priceUsd"))
        if v > 0:
            self.sol_usd, self.sol_t = v, time.time()
        return self.sol_usd

    def scout(self):
        out, seen = [], set(self.S["seen"])
        for u in ("https://api.dexscreener.com/token-profiles/latest/v1", "https://api.dexscreener.com/token-boosts/latest/v1"):
            try:
                for p in http_json(u) or []:
                    m = p.get("tokenAddress")
                    if p.get("chainId") == "solana" and is_addr(m) and m not in seen:
                        seen.add(m); out.append(m)
            except Exception as e:
                log(f"scout error: {e}")
        out = out[: int(self.C["per_cycle"])]
        self.S["seen"] = (self.S["seen"] + out)[-3000:]
        return out

    @staticmethod
    def metrics(p):
        tx = (p.get("txns") or {}).get("h1") or {}
        info = p.get("info") or {}
        created = p.get("pairCreatedAt")
        return {"liq": fin((p.get("liquidity") or {}).get("usd")), "fdv": fin(p.get("fdv") or p.get("marketCap")),
                "age": (time.time() * 1000 - fin(created)) / 60000 if created else None, "vol": fin((p.get("volume") or {}).get("h1")),
                "buys": fin(tx.get("buys")), "sells": fin(tx.get("sells")), "m5": fin((p.get("priceChange") or {}).get("m5")),
                "h1": fin((p.get("priceChange") or {}).get("h1")), "soc": len(info.get("websites") or []) + len(info.get("socials") or [])}

    # ---- 02 filters + rug scan ----
    def filters(self, m, M):
        C, bad = self.C, []
        if m in [x.strip() for x in C["blacklist"].split(",") if x.strip()]: bad.append("blacklisted")
        if not C["min_liq"] <= M["liq"] <= C["max_liq"]: bad.append(f"liquidity ${M['liq']:,.0f} out of range")
        if not C["min_fdv"] <= M["fdv"] <= C["max_fdv"]: bad.append(f"market cap ${M['fdv']:,.0f} out of range")
        if M["age"] is None:
            if C["strict"]: bad.append("unknown pair age")
        elif not C["min_age"] <= M["age"] <= C["max_age"]: bad.append(f"pair age {M['age']:.0f} min out of range")
        if M["vol"] < C["min_vol_h1"]: bad.append("1h volume too low")
        if M["buys"] + M["sells"] < C["min_tx_h1"]: bad.append("too few 1h trades")
        if M["m5"] > C["max_pump_5m"]: bad.append(f"already pumped {M['m5']:.0f}% in 5 min")
        if C["need_socials"] and not M["soc"]: bad.append("no website or socials")
        return bad

    def rug_report(self, m):
        for u in (f"https://api.rugcheck.xyz/v1/tokens/{m}/report", f"https://api.rugcheck.xyz/v1/tokens/{m}/report/summary"):
            try:
                return http_json(u)
            except Exception:
                pass
        return None

    def rug_scan(self, rep, M):
        C, bad = self.C, []
        unk = lambda what: bad.append(f"can't verify {what}") if C["strict"] else None
        if not isinstance(rep, dict):
            return ["RugCheck unavailable (unknown = unsafe)"]
        if rep.get("rugged"): bad.append("marked as RUGGED")
        if "mintAuthority" in rep:
            if C["need_mint_off"] and rep["mintAuthority"]: bad.append("mint authority ON: dev can print tokens")
        else: unk("mint authority")
        if "freezeAuthority" in rep:
            if C["need_freeze_off"] and rep["freezeAuthority"]: bad.append("freeze authority ON: dev can freeze your tokens")
        else: unk("freeze authority")
        lps = [x.get("lp", {}).get("lpLockedPct") for x in rep.get("markets") or [] if isinstance(x, dict)]
        lps = [fin(x) for x in lps if x is not None]
        if lps:
            M["lp"] = max(lps)
            if M["lp"] < C["min_lp_locked"]: bad.append(f"only {M['lp']:.0f}% of liquidity locked")
        else: unk("liquidity lock")
        h = [x for x in rep.get("topHolders") or [] if isinstance(x, dict) and x.get("pct") is not None]
        if h:
            M["top10"] = sum(fin(x["pct"]) for x in h[:10]); big = max(fin(x["pct"]) for x in h)
            ins = sum(fin(x["pct"]) for x in h if x.get("insider"))
            if M["top10"] > C["max_top10"]: bad.append(f"top 10 wallets hold {M['top10']:.0f}%")
            if big > C["max_single"]: bad.append(f"one wallet holds {big:.0f}%")
            if ins > C["max_insider"]: bad.append(f"creator wallets hold {ins:.0f}%")
        else: unk("holder spread")
        risks = [x for x in rep.get("risks") or [] if isinstance(x, dict)]
        dz = [str(x.get("name", "risk"))[:60] for x in risks if str(x.get("level", "")).lower() == "danger"]
        if C["block_danger"] and dz: bad.append("danger: " + ", ".join(dz))
        wn = sum(1 for x in risks if str(x.get("level", "")).lower() == "warn")
        if wn > C["max_warn"]: bad.append(f"{wn} RugCheck warnings")
        if rep.get("score") is not None:
            M["rc"] = fin(rep["score"])
            if M["rc"] > C["max_rc_score"]: bad.append(f"risk score {M['rc']:.0f}")
        if M["buys"] >= C["honey_buys"] and M["sells"] < M["buys"] * C["honey_ratio"] / 100:
            bad.append(f"possible honeypot ({M['buys']:.0f} buys / {M['sells']:.0f} sells)")
        return bad

    # ---- 03 analyst + built-in AI ----
    def rules_score(self, M):
        C = self.C; r = M["buys"] / max(M["buys"] + M["sells"], 1)
        parts = [min(1, M["liq"] / 50000) * C["w_liq"], min(1, M["vol"] / max(M["liq"], 1) / 2) * C["w_turn"],
                 min(1, (M["buys"] + M["sells"]) / 300) * C["w_act"], (1 if .55 <= r <= .8 else .4 if r > .8 else 0) * C["w_ratio"],
                 (1 if 0 < M["m5"] < 25 and M["h1"] > 0 else 0) * C["w_mom"]]
        W = (C["w_liq"] + C["w_turn"] + C["w_act"] + C["w_ratio"] + C["w_mom"]) or 1
        return sum(parts) / W * 100

    @staticmethod
    def feat(M):
        n = M["buys"] + M["sells"]
        return [math.log10(M["liq"] + 1) / 6, min(M["vol"] / max(M["liq"], 1), 5) / 5, min(n, 1000) / 1000, M["buys"] / max(n, 1),
                clamp(M["m5"], -50, 50) / 50, clamp(M["h1"], -100, 200) / 200, min(M["age"] if M["age"] is not None else 60, 1440) / 1440,
                math.log10(M["fdv"] + 1) / 8, 1 if M["soc"] else 0, min(fin(M.get("rc")), 5000) / 5000,
                fin(M.get("top10", 30)) / 100, fin(M.get("lp", 50)) / 100]

    def predict(self, x):
        md = self.S["model"]; z = md["b"] + sum(fin(v) * w for v, w in zip(x, md["w"]))
        return 1 / (1 + math.exp(-clamp(z, -40, 40)))

    def learn(self, x, y):
        if not isinstance(x, list) or len(x) != len(FEATS):
            return
        md, p = self.S["model"], self.predict(x)
        md["recent"] = (md["recent"] + [1 if (p >= .5) == (y == 1) else 0])[-100:]
        md["n"] += 1; g = y - p
        md["w"] = [w + .15 * (g * fin(v) - .001 * w) for w, v in zip(md["w"], x)]
        md["b"] += .15 * g

    def accuracy(self):
        r = self.S["model"]["recent"]
        return round(sum(r) / len(r) * 100) if len(r) >= 10 else None

    def score(self, M):
        s = self.rules_score(M); f = self.feat(M)
        if self.C["ai_local"] and self.S["model"]["n"] >= self.C["min_samples"]:
            s = (1 - self.C["ai_local_weight"] / 100) * s + self.C["ai_local_weight"] / 100 * self.predict(f) * 100
        return r1(s), f

    # ---- shadow learning + backtest tape ----
    def shadow_tick(self):
        st = self.S
        if not self.C["shadow_on"] or not st["shadow"]:
            return
        open_ = st["shadow"][: int(self.C["shadow_max"])]
        res, ok = self.market([s["m"] for s in open_])
        if not ok:
            return
        keep = []
        for s in st["shadow"]:
            if s not in open_:
                keep.append(s); continue
            q, age, dead = res.get(s["m"]), (time.time() - s["t0"]) / 60, False
            if not q or fin(q.get("priceUsd")) <= 0:
                s["miss"] = s.get("miss", 0) + 1; dead = s["miss"] >= 3
            else:
                s["miss"] = 0; c = r1((fin(q["priceUsd"]) / s["p0"] - 1) * 100); path = s.setdefault("path", [])
                s["hi"], s["lo"] = max(s["hi"], c), min(s["lo"], c)
                if (not path or abs(c - path[-1][1]) >= 1 or age - path[-1][0] >= 5) and len(path) < 80:
                    path.append([r1(age), c])
                if s.get("y") is None:
                    if s["lo"] <= self.C["stop_loss"]: s["y"] = 0
                    elif s["hi"] >= self.C["tp1"]: s["y"] = 1
                    elif age >= self.C["max_hold"]: s["y"] = 1 if c > self.C["sim_fee"] * 2 else 0
                    if s.get("y") is not None: self.lesson(s)
            if dead and s.get("y") is None:
                s["y"] = 0; self.lesson(s)
            if dead or age >= 240:
                st["tape"] = ([{"score": s["score"], "path": s.get("path", []), "dead": dead}] + st["tape"])[:300]
            else:
                keep.append(s)
        st["shadow"] = keep

    def lesson(self, s):
        self.learn(s["f"], s["y"]); b = str(int(clamp(s["score"] // 10, 0, 9)))
        k = self.S["buckets"].setdefault(b, {"n": 0, "w": 0}); k["n"] += 1; k["w"] += s["y"]; self.S["lessons"] += 1

    # ---- auto-tune ----
    def apply_changes(self, changes, src):
        done, n = set(), 0
        for k, v, why in changes:
            spec = SCHEMA.get(k)
            if not spec or len(spec) < 4 or not spec[3] or k in done:
                continue
            done.add(k); v = r1(clamp(fin(v), spec[1], spec[2]))
            if v == self.C[k]:
                continue
            self.S["ai_log"] = ([{"t": time.time(), "k": k, "from": self.C[k], "to": v, "why": why, "src": src}] + self.S["ai_log"])[:100]
            self.C[k] = v; n += 1
            log(f"{src}: {k} {v} ({why})")
        if n:
            save_json(CFG_PATH, self.C)
        return n

    def auto_tune(self):
        self.S["last_tune"] = time.time(); ch, bs = [], self.S["buckets"]
        tot = sum(v["n"] for v in bs.values()); pick = None
        for t in (50, 60, 70, 80):
            n = sum(bs[b]["n"] for b in bs if int(b) >= t // 10); w = sum(bs[b]["w"] for b in bs if int(b) >= t // 10)
            if n >= 15 and w / n * 100 >= self.C["target_win"]:
                pick = (t, round(w / n * 100), n); break
        if pick and abs(pick[0] - self.C["min_score"]) >= 5:
            ch.append(("min_score", pick[0], f"tokens scoring {pick[0]}+ hit take-profit {pick[1]}% of the time ({pick[2]} lessons)"))
        elif not pick and tot >= 40 and self.C["min_score"] < 90:
            ch.append(("min_score", self.C["min_score"] + 5, f"no score range reaches the {self.C['target_win']}% target yet"))
        rc = self.S["closed"][:20]
        if len(rc) >= 8:
            cat = lambda c: [x for x in rc if x["why"].startswith(c)]
            avg = lambda a: sum(x["pct"] for x in a) / max(len(a), 1)
            te, tp, tr, sl = cat("time exit"), cat("take-profit 2"), cat("trailing"), cat("stop-loss")
            if len(te) / len(rc) > .4 and avg(te) < 2: ch.append(("max_hold", self.C["max_hold"] - 15, "many trades timed out flat"))
            if len(tp) / len(rc) > .3: ch.append(("tp2", self.C["tp2"] + 25, "many trades hit the top target"))
            if len(tr) / len(rc) > .4 and avg(tr) > 10: ch.append(("trail_pct", self.C["trail_pct"] + 3, "trailing stops closed winners early"))
            if len(sl) / len(rc) > .6: ch.append(("min_score", self.C["min_score"] + 3, "most trades hit the stop-loss"))
        if self.apply_changes(ch, "Built-in AI"):
            self.tg(f"Auto-tune changed {len(ch)} setting(s). Send /status for details.")

    # ---- 04/05 trading ----
    def can_open(self, m):
        st, C = self.S, self.C
        today = datetime.now().strftime("%Y-%m-%d")
        if st["day"] != today: st["day"], st["day_pnl"] = today, 0.0
        if self.halted: return "stopped by Sell all"
        if m in st["pos"]: return "already holding"
        if st["day_pnl"] <= -C["daily_loss"]: return "daily loss limit hit"
        if self.live and st["day_pnl"] <= -C["live_daily_loss"]: return "live daily loss limit hit"
        if time.time() < st["paused_until"]: return "autopilot paused after losses"
        if time.time() < st["cooldown"]: return "cooling down after a loss"
        if len(st["pos"]) >= C["max_open"]: return "max open positions"
        if not self.live and st["cash"] < C["trade_size"]: return "not enough cash"
        return ""

    def buy(self, m, sym, price, M, f, score):
        st, C = self.S, self.C
        why = self.can_open(m)
        if why:
            log(f"skip {sym}: {why}"); return
        entry = price * (1 + C["sim_fee"] / 100)
        if self.live:
            try:
                r = self.live_buy(m)
            except Exception as e:
                self.alert("err", f"Live buy failed for {sym}: {e}"); return
            st["pos"][m] = {"live": True, "sym": sym, "qty": r["ui"], "entry": entry, "cost": r["cost"], "size": r["cost"], "realized": 0,
                            "opened": time.time(), "tp1": False, "peak": price, "last": price, "entry_liq": M["liq"], "f": f, "score": score}
            st["trades"].insert(0, {"t": time.time(), "sym": sym, "side": "BUY", "live": True, "usd": r["cost"], "pnl": 0, "why": f"score {score}", "sig": r["sig"]})
            self.alert("buy", f"LIVE BUY {sym} for {usd(r['cost'])} (score {score})\nhttps://solscan.io/tx/{r['sig']}")
        else:
            st["cash"] -= C["trade_size"]
            st["pos"][m] = {"live": False, "sym": sym, "qty": C["trade_size"] / entry, "entry": entry, "cost": C["trade_size"], "size": C["trade_size"],
                            "realized": 0, "opened": time.time(), "tp1": False, "peak": price, "last": price, "entry_liq": M["liq"], "f": f, "score": score}
            st["trades"].insert(0, {"t": time.time(), "sym": sym, "side": "BUY", "usd": C["trade_size"], "pnl": 0, "why": f"score {score}"})
            self.alert("buy", f"Paper buy {sym} (score {score})")
        st["first_trade"] = st["first_trade"] or time.time(); st["n"]["bought"] += 1

    def book_sell(self, m, price, frac, why, rug=False, manual=False, proceeds=None, sig=None, quiet=False):
        st, C = self.S, self.C; p = st["pos"].get(m)
        if not p:
            return 0
        q = p["qty"] * frac
        got = proceeds if proceeds is not None else q * price * (1 - C["sim_fee"] / 100)
        cost = p["cost"] * frac; pnl = got - cost
        if not p.get("live"): st["cash"] += got
        st["day_pnl"] += pnl; p["qty"] -= q; p["cost"] -= cost; p["realized"] = fin(p.get("realized")) + pnl
        st["trades"].insert(0, {"t": time.time(), "sym": p["sym"], "side": "SELL", "live": bool(p.get("live")), "usd": got, "pnl": pnl, "why": why, "sig": sig})
        st["trades"] = st["trades"][:1000]
        if rug: st["n"]["rug_exit"] += 1
        if not quiet:
            self.alert("rug" if rug else "sell", f"{'RUG EXIT' if rug else 'SOLD'}{' (LIVE)' if p.get('live') else ''} {p['sym']}: {usd(pnl)} · {why}")
        if frac >= .999:
            tot = p["realized"]; del st["pos"][m]
            st["closed"] = ([{"t": time.time(), "sym": p["sym"], "pnl": tot, "pct": tot / (p.get("size") or C["trade_size"]) * 100, "why": why,
                              "rug": rug, "live": bool(p.get("live"))}] + st["closed"])[:500]
            if manual:
                return got
            self.learn(p.get("f"), 1 if tot > 0 else 0)
            if tot < 0:
                st["loss_streak"] += 1
                if C["cooldown_min"]: st["cooldown"] = time.time() + C["cooldown_min"] * 60
                if C["autopilot"] and st["loss_streak"] >= C["pause_losses"]:
                    st["paused_until"] = time.time() + C["pause_min"] * 60; st["loss_streak"] = 0
                    self.alert("err", f"Autopilot paused buys for {C['pause_min']:.0f} min after {C['pause_losses']:.0f} losses in a row")
            else:
                st["loss_streak"] = 0
        return got

    def exit(self, m, price, frac, why, **o):
        p = self.S["pos"].get(m)
        if not p:
            return 0
        if not p.get("live"):
            return self.book_sell(m, price, frac, why, **o)
        if not self.W:
            self.alert("err", f"Can't sell live {p['sym']}: run with --live to unlock the wallet"); return 0
        try:
            r = self.live_sell(m, frac)
        except Exception as e:
            p["sell_fail"] = p.get("sell_fail", 0) + 1
            if p["sell_fail"] in (1, 10, 50): self.alert("err", f"Live sell failed for {p['sym']} (try {p['sell_fail']}): {e}")
            return 0
        if r.get("none"):
            return self.book_sell(m, 0, 1, why + " · no tokens left in wallet", **o)
        return self.book_sell(m, price, r["frac"], why, proceeds=r["got"], sig=r["sig"], **o)

    def manage(self):
        ms = list(self.S["pos"])
        if not ms:
            return
        res, ok = self.market(ms)
        if not ok:
            return
        C = self.C
        for m in ms:
            p, q = self.S["pos"].get(m), res.get(m)
            if not p:
                continue
            if not q or fin(q.get("priceUsd")) <= 0:
                p["miss"] = p.get("miss", 0) + 1
                if p["miss"] >= 3: self.exit(m, 0, 1, "RUG: trading pair disappeared", rug=True)
                continue
            p["miss"] = 0; price = fin(q["priceUsd"]); liq = fin((q.get("liquidity") or {}).get("usd"))
            chg = (price / p["entry"] - 1) * 100; held = (time.time() - p["opened"]) / 60; m5 = fin((q.get("priceChange") or {}).get("m5"))
            p["last"], p["peak"] = price, max(p["peak"], price)
            from_peak, peak_gain = (price / p["peak"] - 1) * 100, (p["peak"] / p["entry"] - 1) * 100
            if p["entry_liq"] and liq < p["entry_liq"] * (1 - C["rug_liq_drop"] / 100): self.exit(m, price, 1, f"RUG: liquidity fell {round((1 - liq / p['entry_liq']) * 100)}%", rug=True)
            elif m5 <= -C["rug_price_drop"]: self.exit(m, price, 1, f"RUG: price {m5:.0f}% in 5 min", rug=True)
            elif chg <= C["stop_loss"]: self.exit(m, price, 1, f"stop-loss {chg:.0f}%")
            elif chg >= C["tp2"]: self.exit(m, price, 1, f"take-profit 2 +{chg:.0f}%")
            elif chg >= C["tp1"] and not p["tp1"]:
                if self.exit(m, price, C["tp1_frac"] / 100, f"take-profit 1 +{chg:.0f}%") > 0 and m in self.S["pos"]: self.S["pos"][m]["tp1"] = True
            elif C["trail_on"] and peak_gain >= C["trail_start"] and from_peak <= -C["trail_pct"]: self.exit(m, price, 1, f"trailing stop {chg:+.0f}%")
            elif held >= C["max_hold"]: self.exit(m, price, 1, f"time exit {chg:+.0f}%")

    def sell_all(self):
        with self.lock:
            self.halted = True; self.running = False
            ms, got, fail = list(self.S["pos"]), 0.0, 0
            for m in ms:
                p = self.S["pos"].get(m)
                got += self.exit(m, p["last"], 1, "sell all", manual=True, quiet=True)
                if m in self.S["pos"]: fail += 1
            swept = 0
            if self.W:
                for t in self.all_tokens():
                    try:
                        self.jup_swap(t["mint"], WSOL, t["raw"], 10_000_000); swept += 1
                    except Exception as e:
                        log(f"couldn't sell leftover {t['mint'][:6]}: {e}")
            self.save()
        msg = f"Sell all: closed {len(ms) - fail} of {len(ms)} positions for {usd(got)}" + (f", sold {swept} leftover tokens" if swept else "") + ". Bot stopped. Send /start to resume."
        self.alert("err", msg)
        return msg

    # ---- live trading (Jupiter Swap V2 + simulation guard) ----
    def rpc(self, method, params):
        d = http_json(self.C["rpc_url"], {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        if d.get("error"):
            raise RuntimeError("RPC: " + str(d["error"].get("message", "error"))[:120])
        return d.get("result")

    def lamports(self):
        return int(fin((self.rpc("getBalance", [self.W.addr, {"commitment": "confirmed"}]) or {}).get("value")))

    def token_bal(self, mint):
        r = self.rpc("getTokenAccountsByOwner", [self.W.addr, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        raw, ui = 0, 0.0
        for a in (r or {}).get("value") or []:
            t = a["account"]["data"]["parsed"]["info"]["tokenAmount"]; raw += int(t["amount"]); ui += fin(t.get("uiAmount"))
        return raw, ui

    def all_tokens(self):
        out = []
        for prog in (TOKEN_PROG, T22_PROG):
            r = self.rpc("getTokenAccountsByOwner", [self.W.addr, {"programId": prog}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
            for a in (r or {}).get("value") or []:
                i = a["account"]["data"]["parsed"]["info"]
                if int(i["tokenAmount"]["amount"]) > 0 and i["mint"] not in self.S["pos"]:
                    out.append({"mint": i["mint"], "raw": int(i["tokenAmount"]["amount"])})
        return out

    def sim_guard(self, tx_b64, max_spend):
        pre = self.lamports()
        s = self.rpc("simulateTransaction", [tx_b64, {"encoding": "base64", "sigVerify": False, "replaceRecentBlockhash": True, "commitment": "confirmed",
                                                      "accounts": {"addresses": [self.W.addr], "encoding": "base64"}}])
        v = (s or {}).get("value") or {}
        if v.get("err"):
            raise RuntimeError("simulation failed: " + json.dumps(v["err"])[:100])
        accs = v.get("accounts") or []
        post = accs[0].get("lamports") if accs and accs[0] else None
        if not isinstance(post, int):
            raise RuntimeError("simulation returned no balance; trade skipped")
        if pre - post > max_spend:
            raise RuntimeError(f"BLOCKED: would spend {(pre - post) / 1e9:.4f} SOL, limit {max_spend / 1e9:.4f}")

    def sign_tx(self, tx: bytearray):
        ns, l = cu_read(tx, 0); msg = bytes(tx[l + ns * 64:]); o = 1 if msg[0] & 0x80 else 0
        n_req = msg[o]; nk, kl = cu_read(msg, o + 3); ko = o + 3 + kl
        for i in range(min(n_req, nk, ns)):
            if msg[ko + i * 32: ko + i * 32 + 32] == self.W.pub:
                tx[l + i * 64: l + i * 64 + 64] = self.W.sign(msg); return bytes(tx)
        raise RuntimeError("bot wallet is not a signer on this transaction")

    def jup_swap(self, in_mint, out_mint, raw, max_spend):
        hd = {"x-api-key": self.C["jup_key"]} if self.C["jup_key"] else {}
        q = urllib.parse.urlencode({"inputMint": in_mint, "outputMint": out_mint, "amount": str(raw), "taker": self.W.addr, "slippageBps": str(int(self.C["slippage_bps"]))})
        o = http_json("https://api.jup.ag/swap/v2/order?" + q, headers=hd)
        if not o.get("transaction"):
            raise RuntimeError(o.get("errorMessage") or o.get("errorCode") or "no route for this swap")
        self.sim_guard(o["transaction"], max_spend)
        signed = self.sign_tx(bytearray(base64.b64decode(o["transaction"])))
        r = http_json("https://api.jup.ag/swap/v2/execute", {"signedTransaction": base64.b64encode(signed).decode(), "requestId": o["requestId"]}, headers=hd)
        if r.get("status") != "Success":
            raise RuntimeError(r.get("error") or f"swap failed, code {r.get('code')}")
        return {"sig": str(r.get("signature", "")), "in": int(r.get("inputAmountResult") or r.get("totalInputAmount") or raw),
                "out": int(r.get("outputAmountResult") or r.get("totalOutputAmount") or o.get("outAmount") or 0)}

    def live_buy(self, mint):
        sp = self.sol_price()
        if sp <= 0: raise RuntimeError("no SOL price")
        lam = int(min(self.C["trade_size"], self.C["live_max_trade"]) / sp * 1e9)
        if self.lamports() - lam < self.C["sol_reserve"] * 1e9: raise RuntimeError("not enough SOL in the bot wallet")
        r = self.jup_swap(WSOL, mint, lam, lam + 12_000_000)
        raw = ui = 0
        for _ in range(4):
            time.sleep(1.5); raw, ui = self.token_bal(mint)
            if raw: break
        if not raw: raise RuntimeError("swap sent but no tokens arrived yet; check the wallet")
        return {"sig": r["sig"], "ui": ui, "cost": r["in"] / 1e9 * sp}

    def live_sell(self, mint, frac):
        raw, _ = self.token_bal(mint)
        if not raw: return {"none": True}
        amt = raw if frac >= .999 else raw * round(frac * 1e6) // 1_000_000
        if amt <= 0: return {"none": True}
        r = self.jup_swap(mint, WSOL, amt, 10_000_000)
        return {"got": r["out"] / 1e9 * self.sol_price(), "sig": r["sig"], "frac": 1 if frac >= .999 else amt / raw}

    def withdraw(self, sol=None):
        to = self.C["withdraw_to"]
        if not is_addr(to): raise RuntimeError("set withdraw_to in config.json to your Phantom address first")
        if to == self.W.addr: raise RuntimeError("withdraw_to is the bot wallet itself")
        bal, fee = self.lamports(), 5000
        lam = int(sol * 1e9) if sol else bal - fee
        if lam <= 0 or lam + fee > bal: raise RuntimeError(f"not enough SOL (have {bal / 1e9:.4f})")
        bh = b58d((self.rpc("getLatestBlockhash", [{"commitment": "confirmed"}]) or {}).get("value", {}).get("blockhash", ""))
        if len(bh) != 32: raise RuntimeError("bad blockhash")
        msg = bytes([1, 0, 1]) + cu_write(3) + self.W.pub + b58d(to) + bytes(32) + bh + cu_write(1) + bytes([2]) + cu_write(2) + bytes([0, 1]) + cu_write(12) + struct.pack("<IQ", 2, lam)
        tx = base64.b64encode(cu_write(1) + self.W.sign(msg) + msg).decode()
        s = self.rpc("simulateTransaction", [tx, {"encoding": "base64", "sigVerify": True, "commitment": "confirmed"}])
        if (s or {}).get("value", {}).get("err"): raise RuntimeError("simulation failed: " + json.dumps(s["value"]["err"])[:100])
        sig = self.rpc("sendTransaction", [tx, {"encoding": "base64", "preflightCommitment": "confirmed"}])
        return lam, sig

    # ---- main loop ----
    def equity(self):
        if self.live and self.W:
            try:
                return self.lamports() / 1e9 * self.sol_price() + sum(p["qty"] * p["last"] for p in self.S["pos"].values() if p.get("live"))
            except Exception:
                return 0
        return self.S["cash"] + sum(p["qty"] * p["last"] * (1 - self.C["sim_fee"] / 100) for p in self.S["pos"].values() if not p.get("live"))

    def cycle(self):
        with self.lock:
            self.manage(); self.shadow_tick()
            if not self.running:
                return
            for m in self.scout():
                res, _ = self.market([m]); p = res.get(m); self.S["n"]["scanned"] += 1
                if not p or fin(p.get("priceUsd")) <= 0:
                    self.S["n"]["filter"] += 1; continue
                sym = str((p.get("baseToken") or {}).get("symbol") or m[:6])[:20]; M = self.metrics(p)
                bad = self.filters(m, M)
                if bad:
                    self.S["n"]["filter"] += 1; log(f"· {sym}: {bad[0]}"); continue
                bad = self.rug_scan(self.rug_report(m), M)
                if bad:
                    self.S["n"]["rug"] += 1; log(f"✖ {sym} RUG RISK: {'; '.join(bad[:3])}"); continue
                sc, f = self.score(M)
                if self.C["shadow_on"] and len(self.S["shadow"]) < 200:
                    self.S["shadow"].append({"m": m, "f": f, "p0": fin(p["priceUsd"]), "t0": time.time(), "hi": 0, "lo": 0, "score": sc})
                if sc < self.C["min_score"]:
                    self.S["n"]["score"] += 1; log(f"· {sym}: score {sc} below {self.C['min_score']}"); continue
                log(f"✔ {sym} passed every check, score {sc}")
                self.buy(m, sym, fin(p["priceUsd"]), M, f, sc)
            if self.C["auto_tune"] and time.time() - self.S["last_tune"] > self.C["tune_every"] * 60:
                self.auto_tune()
            self.save()

    def status_text(self):
        st = self.S; c = st["closed"]; wins = sum(1 for x in c if x["pnl"] > 0)
        lines = [f"{'LIVE' if self.live else 'Paper'} · {'running' if self.running else 'stopped'}",
                 f"Balance: {usd(self.equity())} · today {usd(st['day_pnl'])}",
                 f"Open: {len(st['pos'])} · closed {len(c)} · win rate {round(wins / len(c) * 100) if c else '–'}%",
                 f"Scanned {st['n']['scanned']} · rugs blocked {st['n']['rug']} · rug exits {st['n']['rug_exit']}",
                 f"AI lessons {st['lessons']} · accuracy {self.accuracy() or '–'}% · min score {self.C['min_score']}"]
        for m, p in st["pos"].items():
            lines.append(f"  {p['sym']}: {(p['last'] / p['entry'] - 1) * 100:+.1f}% · {usd(p['qty'] * p['last'])}")
        return "\n".join(lines)


# ───────────── Telegram commands ─────────────
def telegram_loop(E):
    off, armed = 0, 0
    while True:
        t, chat = E.C["telegram_token"], str(E.C["telegram_chat"])
        if not t or not chat:
            time.sleep(30); continue
        try:
            d = http_json(f"https://api.telegram.org/bot{t}/getUpdates?timeout=25&offset={off}", timeout=35)
            for u in d.get("result", []):
                off = u["update_id"] + 1; msg = u.get("message") or {}
                if str((msg.get("chat") or {}).get("id")) != chat:
                    continue  # only you can control the bot
                cmd = (msg.get("text") or "").strip().lower()
                if cmd in ("/status", "/positions"): E.tg(E.status_text())
                elif cmd == "/stop": E.running = False; E.tg("Stopped opening new trades. Open positions are still managed.")
                elif cmd == "/start": E.running, E.halted = True, False; E.tg("Started.")
                elif cmd == "/sellall":
                    armed = time.time(); E.tg("Send /sellall confirm within 60 seconds to sell everything and stop.")
                elif cmd == "/sellall confirm" and time.time() - armed < 60:
                    armed = 0; E.tg(E.sell_all())
                elif cmd.startswith("/"): E.tg("Commands: /status /positions /stop /start /sellall")
        except Exception as e:
            log(f"Telegram poll error: {e}"); time.sleep(10)


# ───────────── local dashboard ─────────────
def dashboard(E):
    port = int(E.C["dashboard_port"])
    if not port:
        return

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _ok(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return secrets.compare_digest((q.get("k") or [""])[0], E.C["dashboard_key"])

        def _send(self, code, body, ctype="text/html; charset=utf-8"):
            b = body.encode(); self.send_response(code)
            self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
            self.send_header("X-Frame-Options", "DENY"); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            if not self._ok():
                return self._send(403, "Forbidden: add ?k=<dashboard_key from config.json>")
            import html
            rows = "".join(f"<tr><td>{datetime.fromtimestamp(t['t']):%m-%d %H:%M}</td><td>{html.escape(str(t['sym']))}</td><td>{t['side']}{' LIVE' if t.get('live') else ''}</td>"
                           f"<td>{usd(t['usd'])}</td><td>{usd(t['pnl']) if t['side'] == 'SELL' else ''}</td><td>{html.escape(str(t['why']))}</td></tr>" for t in E.S["trades"][:60])
            k = urllib.parse.quote(E.C["dashboard_key"])
            self._send(200, f"""<!DOCTYPE html><html><head><meta name=viewport content="width=device-width,initial-scale=1"><meta http-equiv=refresh content=20><title>Meme Scout 24/7</title>
<style>body{{margin:0;background:#050407;color:#fbf3ea;font:16px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;padding:18px;background-image:radial-gradient(ellipse at 10% 0,rgba(255,61,61,.2),transparent 60%),radial-gradient(ellipse at 90% 20%,rgba(255,122,26,.15),transparent 60%)}}
h1{{margin:0 0 10px;background:linear-gradient(90deg,#ff3d3d,#ff7a1a,#c8f53a);-webkit-background-clip:text;color:transparent}}pre{{background:#140c0e;border:1px solid #33221f;border-radius:14px;padding:14px;white-space:pre-wrap}}
table{{width:100%;border-collapse:collapse;font-size:14px}}td{{padding:7px;border-bottom:1px solid #33221f}}.wrap{{overflow-x:auto}}
button{{font:inherit;font-weight:700;min-height:44px;padding:0 18px;border:0;border-radius:12px;color:#fff;background:linear-gradient(135deg,#ff3d3d,#ff7a1a)}}</style></head>
<body><h1>Meme Scout 24/7</h1><pre>{html.escape(E.status_text())}</pre>
<form method=post action="/sellall?k={k}"><button>Sell all and stop</button></form><h2>Recent trades</h2><div class=wrap><table>{rows}</table></div></body></html>""")

        def do_POST(self):
            if not self._ok():
                return self._send(403, "Forbidden")
            if self.path.startswith("/sellall"):
                msg = E.sell_all(); return self._send(200, f"<p>{msg}</p><a href='/?k={urllib.parse.quote(E.C['dashboard_key'])}' style='color:#c8f53a'>Back</a>")
            self._send(404, "Not found")

    host = "0.0.0.0" if E.C["dashboard_public"] else "127.0.0.1"
    srv = ThreadingHTTPServer((host, port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"Dashboard: http://{'<this-computer-ip>' if host == '0.0.0.0' else '127.0.0.1'}:{port}/?k={E.C['dashboard_key']}")


# ───────────── backtest ─────────────
def simulate(t, P, C):
    if t["score"] < P["min_score"] or not t["path"]:
        return None
    f = C["sim_fee"] / 100; ret = lambda c: (1 + c / 100) * (1 - f) / (1 + f) - 1
    left, got, peak, tp1 = 1.0, 0.0, 0.0, False
    for m, c in t["path"]:
        peak = max(peak, c)
        trail = C["trail_on"] and peak >= C["trail_start"] and ((1 + c / 100) / (1 + peak / 100) - 1) * 100 <= -P["trail_pct"]
        if m > P["max_hold"] or c <= P["stop_loss"] or c >= P["tp2"] or trail:
            return (got + left * ret(c)) * 100
        if not tp1 and c >= P["tp1"]:
            tp1 = True; q = left * P["tp1_frac"] / 100; got += q * ret(c); left -= q
    return (got + left * (-1 if t["dead"] else ret(t["path"][-1][1]))) * 100


def backtest_cmd(C, S):
    tape = S["tape"]
    if len(tape) < 20:
        print(f"Needs 20 recorded tokens; {len(tape)} so far. Leave the bot running (each records for 4 hours)."); return
    keys = ["min_score", "stop_loss", "tp1", "tp1_frac", "tp2", "trail_pct", "max_hold"]
    def run(P):
        r = [x for x in (simulate(t, P, C) for t in tape) if x is not None]
        return len(r), (round(sum(1 for x in r if x > 0) / len(r) * 100) if r else 0), sum(x / 100 * C["trade_size"] for x in r)
    cur = {k: C[k] for k in keys}; out = []
    for ms in (50, 55, 60, 65, 70, 75, 80, 85):
        for sl in (-15, -20, -25, -30, -40):
            for tp1 in (30, 50, 80):
                for tp2 in (60, 100, 150, 250):
                    if tp2 > tp1:
                        P = {**cur, "min_score": ms, "stop_loss": sl, "tp1": tp1, "tp2": tp2}; n, w, u = run(P)
                        if n >= 8: out.append((u, n, w, P))
    n, w, u = run(cur)
    print(f"{len(tape)} recorded tokens.\nCurrent settings: {n} trades, {w}% wins, {usd(u)} total")
    for u, n, w, P in sorted(out, key=lambda x: -x[0])[:3]:
        print(f"  min_score {P['min_score']}, stop_loss {P['stop_loss']}, tp1 {P['tp1']}, tp2 {P['tp2']}: {n} trades, {w}% wins, {usd(u)}")
    print("Past results from a small sample don't guarantee future results. Edit config.json to apply a row.")


# ───────────── CLI ─────────────
def main():
    a = sys.argv[1:]
    cmd = a[0] if a else "run"
    C = load_cfg()
    if cmd == "wallet":
        sub = a[1] if len(a) > 1 else "address"
        if sub == "create":
            p1 = getpass.getpass("New password (12+ characters): ")
            if len(p1) < 12 or p1 != getpass.getpass("Repeat: "):
                sys.exit("Passwords too short or don't match.")
            w = BotWallet.create(p1); print(f"Bot wallet created.\nDeposit address: {w.addr}\nNow run:  python3 memescout_bot.py wallet backup   and store the key offline.")
        elif sub == "address":
            with open(KEY_PATH) as f: print(json.load(f)["addr"])
        elif sub == "backup":
            w = BotWallet.open(getpass.getpass("Password: "))
            print("BACKUP KEY (anyone with this controls the bot wallet; import into Phantom with 'Import private key'):\n" + b58e(w._seed + w.pub))
        return
    if cmd == "withdraw":
        w = BotWallet.open(getpass.getpass("Bot wallet password: "))
        E = Engine(C, live=True, wallet=w)
        if any(p.get("live") for p in E.S["pos"].values()):
            sys.exit("Live positions are still open. Sell them first (Telegram /sellall or the dashboard).")
        amt = fin(a[1]) if len(a) > 1 else None
        if input(f"Send {amt or 'ALL'} SOL to {C['withdraw_to']}? Type YES: ") != "YES":
            sys.exit("Cancelled.")
        lam, sig = E.withdraw(amt); print(f"Sent {lam / 1e9:.4f} SOL. https://solscan.io/tx/{sig}"); return
    S = Engine(C).S
    if cmd == "backtest":
        backtest_cmd(C, S); return
    if cmd == "status":
        print(Engine(C).status_text()); return
    if cmd != "run":
        sys.exit(__doc__)
    live, w = "--live" in a, None
    if live:
        w = BotWallet.open(getpass.getpass("Bot wallet password: "))
        if not is_addr(C["withdraw_to"]):
            sys.exit("Set withdraw_to in config.json to your Phantom address before trading live.")
        print(f"\n*** LIVE TRADING with real money from {w.addr} ***\nMax {usd(min(C['trade_size'], C['live_max_trade']))} per trade, "
              f"stops for the day after {usd(C['live_daily_loss'])} lost.")
        if input("Type REAL MONEY to continue: ").strip().upper() != "REAL MONEY":
            sys.exit("Cancelled.")
    E = Engine(C, live=live, wallet=w)
    if live and not E.S["live_start_usd"]:
        E.S["live_start_usd"] = E.equity()
    dashboard(E)
    threading.Thread(target=telegram_loop, args=(E,), daemon=True).start()
    E.alert("err", f"Meme Scout 24/7 started in {'LIVE' if live else 'paper'} mode.")
    log("Running. Ctrl+C to stop (open positions stay saved).")
    while True:
        try:
            E.cycle()
            time.sleep(max(10, C["poll"]))
        except KeyboardInterrupt:
            E.save(); log("Stopped. Positions are saved in state.json."); break
        except Exception as e:
            log(f"cycle error: {e}"); time.sleep(max(10, C["poll"]))


if __name__ == "__main__":
    main()
