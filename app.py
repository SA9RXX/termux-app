#!/usr/bin/env python3
# =====================================================================================================
#   SA9R MUSIC  -  a Free Fire music bot in ONE file
#
#   Run it:        python app.py
#
#   Accounts:      the account below becomes account a1. Add more from Telegram (/addacc UID PASSWORD): every key borrows a free one.
#   What it does:  you give it a squad code, it comes, reads the squad info, goes SOLO and stays connected to the
#                  squad's voice room and WAITS. You choose the songs from the website (search, play, queue).
#
#   Website + keys:  the same program serves a control website (black / white) and, if tg_token is set,
#                    a Telegram bot that creates the access keys (coupons).  See "WEBSITE" below.
#
#   Commands (send them in the SQUAD chat once the bot is inside, only the owner is obeyed):
#       m <squad code> [song]    come to my squad (song optional)  p <song or link>   play now
#       q <song>                 add to the queue                 skip  pause  resume  vol 80  np  list
#       leave                    disconnect                       help
#
#   Needs:  python 3.9+, ffmpeg, and  pip install pycryptodome requests protobuf protobuf-decoder pyjwt
#           google-play-scraper yt-dlp     (missing pip packages are installed automatically)
# =====================================================================================================

# ------------------------------------------------ EDIT HERE ------------------------------------------
uid = "8556603693"                                                                # your FIRST bot account (more accounts: Telegram /addacc)
pw = "92CEC6348D0573ACE91626B629B6FF2718762BED459FB7A8B34AC86B075EF571"            # its password
owner = "16008033277"                                                               # YOUR uid: only you can control the bot
region = "ME"                                                                     # server region of the account
web_port = 8080                  # the website:  http://<your phone ip>:8080      (0 = no website)
tg_token = "8640552706:AAF3h-vZMX6QIX2tkYimrnpl71EtoPUkv_M"                    # Telegram bot token from @BotFather   ("" = no Telegram bot)
tg_admin = "8242739169"                    # YOUR Telegram numeric id (send /id to your bot to see it): only you create keys
site_url = ""                    # optional: the public address of the site, shown when a key is created
site_owner_pass = ""             # password of the owner panel  (site/owner).  "" = a strong random one is created (Telegram: /ownerpass)
# ------------------------------------------------------------------------------------------------------

import asyncio, base64, hashlib, io, json, os, random, re, struct, subprocess, sys, tarfile, threading, time, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
LIBS_DIR = os.path.join(HERE, ".sa9r_music")          # the embedded helper modules are unpacked here
VERSION = "music-3.0"


# ------------------------------------------------ pip packages ---------------------------------------
def _ensure_packages():
    need = [("Crypto", "pycryptodome"), ("requests", "requests"), ("google.protobuf", "protobuf"),
            ("protobuf_decoder", "protobuf-decoder"), ("jwt", "pyjwt"), ("google_play_scraper", "google-play-scraper"),
            ("yt_dlp", "yt-dlp")]
    for mod, pip_name in need:
        try:
            __import__(mod)
        except Exception:
            print(f"[SETUP] installing {pip_name} ...")
            for extra in ([], ["--break-system-packages"]):
                r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", pip_name] + extra,
                                   capture_output=True, text=True)
                if r.returncode == 0:
                    break
            else:
                print(f"[SETUP] could not install {pip_name}:  pip install {pip_name}")


_ensure_packages()
import requests, urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# ------------------------------------------------ ONE log file ---------------------------------------
LOG_PATH = os.path.join(HERE, "bot_full.log")
_log_lock = threading.Lock()


def _stamp():
    t = time.time()
    return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int((t % 1) * 1000):03d}"


def _log_raw(text):
    try:
        with _log_lock:
            if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 6_000_000:   # keep it small
                os.replace(LOG_PATH, LOG_PATH + ".1")
            with open(LOG_PATH, "a", encoding="utf-8", errors="replace") as f:
                for line in str(text).splitlines():
                    if line.strip():
                        f.write(f"{_stamp()} {line}\n")
    except Exception:
        pass


def log(tag, msg=""):
    _log_raw(f"[{tag}] {msg}")


def log_err(tag, exc=None, msg=""):
    import traceback
    e = exc if exc is not None else sys.exc_info()[1]
    body = f"[ERROR:{tag}] {msg} {type(e).__name__ if e else ''}: {e}\n"
    if e is not None and getattr(e, "__traceback__", None):
        body += "".join(traceback.format_exception(type(e), e, e.__traceback__))
    _log_raw(body)
    print(f"[ERR] {tag}: {type(e).__name__ if e else ''}: {e}")


_noisy = {}


def noisy(tag, key, msg, first=3, every=200):
    n = _noisy[(tag, key)] = _noisy.get((tag, key), 0) + 1
    if n <= first or n % every == 0:
        log(tag, f"{msg} (#{n})")


class _Tee:
    """everything that is printed also goes to bot_full.log"""
    def __init__(self, stream):
        self.s = stream

    def write(self, t):
        try:
            self.s.write(t)
        except Exception:
            pass
        _log_raw(t)

    def flush(self):
        try:
            self.s.flush()
        except Exception:
            pass

    def __getattr__(self, n):
        return getattr(self.s, n)


def _env_report():
    import platform, shutil
    from importlib import metadata

    def ver(n):
        try:
            return metadata.version(n)
        except Exception:
            return "MISSING"
    log("ENV", f"{VERSION} | python {platform.python_version()} {platform.system()} {platform.machine()} | "
               f"yt-dlp {ver('yt-dlp')} | pycryptodome {ver('pycryptodome')} | protobuf {ver('protobuf')} | "
               f"ffmpeg {'OK' if shutil.which('ffmpeg') else 'NOT FOUND'}")


# =====================================================================================================
#  LOGIN  (the engine of the working 4_ bot: reads the CURRENT game version from the version server)
# =====================================================================================================
AES_KEY, AES_IV = b"Yg&tc%DEuh6%Zc^8", b"6oyZDr22E3ychjM%"
REGION_LANG = {"BD": "bn", "IND": "hi", "PK": "ur", "SG": "en", "ID": "id", "ME": "ar", "VN": "vi", "TW": "zh",
               "CIS": "ru", "TH": "th", "EU": "en", "US": "en", "SAC": "es", "LK": "en", "BR": "pt"}
LOGIN_HEADERS = {
    "User-Agent": "UnityPlayer/2018.4.12f1 (UnityWebRequest/1.0, libcurl/8.5.0-DEV)", "Connection": "Keep-Alive",
    "Accept-Encoding": "gzip", "Content-Type": "application/x-www-form-urlencoded", "Expect": "100-continue",
    "X-Unity-Version": "2018.4.12f1", "X-GA-SV": "1789535859", "X-GA": "v1 1", "ReleaseVersion": "OB55"}


# ---- tiny protobuf writer / reader (no generated classes needed for the login)
def _pv(n):
    out = bytearray()
    n &= 0xFFFFFFFFFFFFFFFF
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pf(field, val):
    if isinstance(val, dict):
        inner = b"".join(_pf(k, v) for k, v in val.items())
        return _pv(field << 3 | 2) + _pv(len(inner)) + inner
    if isinstance(val, bool):
        val = int(val)
    if isinstance(val, int):
        return _pv(field << 3) + _pv(val)
    raw = val.encode() if isinstance(val, str) else bytes(val)
    return _pv(field << 3 | 2) + _pv(len(raw)) + raw


def pb_encode(d):
    return b"".join(_pf(k, v) for k, v in d.items())


def pb_decode(buf):
    """-> {field: [values]}   values: int | bytes"""
    out, i = {}, 0
    while i < len(buf):
        key = 0
        s = 0
        while True:
            b = buf[i]; i += 1
            key |= (b & 0x7F) << s; s += 7
            if not b & 0x80:
                break
        f, w = key >> 3, key & 7
        if w == 0:
            v = s = 0
            while True:
                b = buf[i]; i += 1
                v |= (b & 0x7F) << s; s += 7
                if not b & 0x80:
                    break
        elif w == 2:
            n = s = 0
            while True:
                b = buf[i]; i += 1
                n |= (b & 0x7F) << s; s += 7
                if not b & 0x80:
                    break
            v, i = bytes(buf[i:i + n]), i + n
        elif w == 1:
            v, i = int.from_bytes(buf[i:i + 8], "little"), i + 8
        elif w == 5:
            v, i = int.from_bytes(buf[i:i + 4], "little"), i + 4
        else:
            raise ValueError("bad wire type")
        out.setdefault(f, []).append(v)
    return out


def _first(d, f, default=None):
    v = d.get(f)
    return v[0] if v else default


def _text(b):
    return b.decode("utf-8", "ignore") if isinstance(b, (bytes, bytearray)) else (str(b) if b is not None else None)


def _aes_enc(data):
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad
    return AES.new(AES_KEY, AES.MODE_CBC, AES_IV).encrypt(pad(data, 16))


def _aes_dec(data):
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import unpad
    return unpad(AES.new(AES_KEY, AES.MODE_CBC, AES_IV).decrypt(data), 16)


def play_store_version():
    try:
        from google_play_scraper import app as _app
        return _app("com.dts.freefireth", lang="hi", country="id").get("version") or "1.132.8"
    except Exception:
        return "1.132.8"


def version_config(region_name):
    """-> (release 'OBxx', client version, login server url)"""
    app_version = play_store_version()
    lang = REGION_LANG.get(region_name, "ar")
    url = (f"https://version.ggwhitehawk.com/live/ver.php?version={app_version}&lang={lang}&device=android"
           f"&channel=android&appstore=googleplay&region={region_name}&whitelist_version=1.3.0&whitelist_sp_version=1.0.0")
    r = requests.get(url, timeout=15, verify=False)
    d = r.json()
    log("LOGIN", f"version server: release={d.get('latest_release_version')} client={d.get('remote_version')} "
                 f"server={d.get('server_url')} (play store {app_version})")
    return d.get("latest_release_version"), d.get("remote_version"), d.get("server_url")


def access_token(account_uid, password):
    hdrs = {"Host": "100067.connect.garena.com",
            "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 12; SM-G998B Build/SP1A.210812.016)",
            "Content-Type": "application/x-www-form-urlencoded", "Accept-Encoding": "gzip, deflate, br", "Connection": "close"}
    data = {"uid": str(account_uid), "password": str(password), "response_type": "token", "client_type": "2",
            "client_secret": "2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3", "client_id": "100067"}
    last = ""
    for _ in range(3):
        try:
            r = requests.post("https://100067.connect.garena.com/oauth/guest/token/grant", headers=hdrs, data=data,
                              timeout=15, verify=False)
            if r.status_code == 200:
                j = r.json()
                return j.get("open_id"), j.get("access_token"), j.get("platform", 4)
            last = f"HTTP {r.status_code} {r.text[:120]}"
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
        time.sleep(0.6)
    log("LOGIN", f"access token failed: {last}")
    return None


def _pb_field(field, val):
    return _pf(field, val)


_PUBLIC_IP = None


def _public_ip():
    """The server may tie the session to the IP sent at login, so send the real one (fallback: the old fixed value)."""
    global _PUBLIC_IP
    if _PUBLIC_IP is None:
        _PUBLIC_IP = "146.70.228.82"
        for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
            try:
                import urllib.request
                ip = urllib.request.urlopen(url, timeout=4).read().decode().strip()
                if 7 <= len(ip) <= 15 and ip.count(".") == 3:
                    _PUBLIC_IP = ip
                    break
            except Exception:
                continue
        log("LOGIN", f"client ip sent to the game server: {_PUBLIC_IP}")
    return _PUBLIC_IP


async def build_majorlogin_payload(open_id, access_token, platform,
                                   client_version="1.132.21", region="ME", field_29=None):
    try:
        from Pb2 import MajoRLoGinrEq_pb2 as ML
        proto = ML.MajorLogin()
        reg = (region or "ME").upper()

        proto.event_time = "2026-11-20 01:48:57"
        proto.game_name = "free fire"
        proto.platform_id = 1
        proto.client_version = str(client_version)
        proto.client_version_code = "2019121229"
        proto.system_software = "Android OS 9 / API-28 (PQ3A.190705.10211540/G9700FXXU1APFO)"
        proto.system_hardware = "Handheld"
        proto.device_type = "Handheld"
        proto.screen_width = 1600
        proto.screen_height = 900
        proto.screen_dpi = "240"
        proto.processor_details = "x86-64 SSE3 SSE4.1 SSE4.2 AVX | 2865 | 6"
        proto.memory = 5955
        proto.gpu_renderer = "Adreno (TM) 750"
        proto.gpu_version = "OpenGL ES 3.1 v1"

        proto.unique_device_id = "Google|17a9ee9d-9d90-4dd3-8590-f38a77550918"
        proto.client_ip = _public_ip()
        proto.language = "ar"
        proto.open_id = str(open_id)
        proto.open_id_type = "4"
        proto.login_open_id_type = 1
        proto.access_token = str(access_token)
        proto.login_by = 3

        proto.platform_sdk_id = 1
        proto.origin_platform_type = "4"
        proto.primary_platform_type = "4"
        proto.reg_avatar = 1
        proto.channel_type = 3
        proto.telecom_operator = "Mobinil"
        proto.network_operator_a = "Mobinil"
        proto.network_type = "WIFI"
        proto.network_type_a = "WIFI"

        proto.cpu_type = 2
        proto.cpu_architecture = "64"
        proto.graphics_api = "OpenGLES2"
        proto.supported_astc_bitset = 4095
        proto.client_using_version = "7428b253defc164018c604a1ebbfebdf"
        proto.loading_time = 11560
        proto.release_channel = "android"
        proto.extra_info = "KqsHT+0orxtYxPN1pM1vVEODfLE6B+nRmi10eddD5G6mNmEnvz7XG5cSoT8IWhOlKNdu6yw9Yb/eiVeUzc4HkEGJd5NQumjhWsJ37giSsvSkyaFI"
        proto.android_engine_init_flag = 111207
        proto.if_push = 1
        proto.is_vpn = 0
        proto.memory_available.version = 55
        proto.memory_available.hidden_value = 81

        proto.external_storage_total = 50504
        proto.external_storage_available = 48107
        proto.internal_storage_total = 2519
        proto.internal_storage_available = 685
        proto.game_disk_storage_total = 23195
        proto.game_disk_storage_available = 25336
        proto.external_sdcard_total_storage = 50345
        proto.external_sdcard_avail_storage = 50504

        proto.library_path = "/data/app/com.dts.freefireth-ZV2wc_jbXstfGy4tz9iVXg==/lib/arm64"
        proto.library_token = "b8e0cd5e295eee42f5860d3c86e483dd|/data/app/com.dts.freefireth-ZV2wc_jbXstfGy4tz9iVXg==/base.apk"

        base_payload = proto.SerializeToString()

        extra = b""
        extra += _pb_field(25, "vivo V2266A")
        extra += _pb_field(26, reg)
        if field_29:
            extra += _pb_field(29, str(field_29))
        extra += _pb_field(96, '{"cur_rate":null,"support_etc2":false}')
        extra += _pb_field(97, 1)
        extra += _pb_field(98, 1)
        extra += _pb_field(99, "4")
        extra += _pb_field(100, "4")
        extra += _pb_field(102, b"\x14\x00C\x17UX\n\x06HVZF\rY@^Fj^\x00T\x04[TQu_\x03W>\r\x0f7")
        extra += _pb_field(104, 65816)
        extra += _pb_field(105, 1)
        extra += _pb_field(106, "https://dl.ak.freefiremobile.com/live/ABHotUpdates/|https://core-ak.freefiremobile.com/live/ABHotUpdates/|ac2c27398b1d5d95a4b6b6e04fa94066")
        extra += _pb_field(107, "1.738b29e2ac8351b8")

        return _aes_enc(base_payload + extra)
    except Exception as e:
        log_err("LOGIN", e, "build_majorlogin_payload failed")
        raise


def _parse_major_res(content):
    """The MajorLogin answer can start with a few junk bytes before the real protobuf.
    Try every start offset (like the working bot) and keep the first parse that has uid/token/key/iv."""
    for off in range(min(128, len(content))):
        try:
            d = pb_decode(content[off:])
        except Exception:
            continue
        uid_, tok_, key_, iv_ = _first(d, 1), _first(d, 8), _first(d, 22), _first(d, 23)
        if (isinstance(uid_, int) and 10 ** 8 < uid_ < 10 ** 13 and isinstance(tok_, (bytes, bytearray))
                and bytes(tok_).startswith(b"eyJ") and isinstance(key_, (bytes, bytearray)) and len(key_) == 16
                and isinstance(iv_, (bytes, bytearray)) and len(iv_) == 16):
            return d                                           # a real answer (not a mis-aligned parse)
    return None


def do_login(account_uid, password, region_name):
    """-> dict with everything the TCP part needs, or (None, reason)"""
    if LIBS_DIR not in sys.path:
        load_libs()
    try:
        release, client_version, server_url = version_config(region_name)
    except Exception as e:
        return None, f"version server unreachable ({type(e).__name__}: {e})"
    if not (release and client_version and server_url):
        return None, "the version server returned no data (region / game version?)"
    tg = access_token(account_uid, password)
    if not tg:
        return None, "wrong uid / password (Garena refused the guest login)"
    open_id, acc_token, platform = tg
    payload = asyncio.run(build_majorlogin_payload(open_id, acc_token, platform, client_version=client_version, region=region_name))
    hdr = dict(LOGIN_HEADERS, ReleaseVersion=str(release))
    base = server_url if server_url.endswith("/") else server_url + "/"
    try:
        r = requests.post(base + "MajorLogin", headers=hdr, data=payload, timeout=20, verify=False)
    except Exception as e:
        return None, f"MajorLogin request failed ({type(e).__name__}: {e})"
    if r.status_code != 200 or len(r.content) < 40:
        return None, f"MajorLogin refused: HTTP {r.status_code}, {len(r.content)} bytes {r.text[:80]!r} (banned / wrong region?)"
    res = _parse_major_res(r.content)
    if res is None:
        return None, f"MajorLogin answer is not protobuf ({len(r.content)} bytes): {r.content[:60].hex()}"
    acc = _first(res, 1)
    token = _text(_first(res, 8))
    url = _text(_first(res, 10)) or server_url
    key = _first(res, 22)
    iv = _first(res, 23)
    ts = _first(res, 21) or int(time.time())
    if not (acc and token and key and iv):
        have = {k: (len(v[0]) if isinstance(v[0], (bytes, bytearray)) else v[0]) for k, v in res.items()}
        return None, f"MajorLogin answer is missing fields; it contains {have}"
    log("LOGIN", f"MajorLogin OK: uid={acc} region={_text(_first(res, 2))} key={len(key)}B iv={len(iv)}B ts={ts}")
    # --- GetLoginData: the addresses of the online and chat servers
    hdr2 = dict(hdr, Authorization=f"Bearer {token}")
    try:
        r2 = requests.post(url.rstrip("/") + "/GetLoginData", headers=hdr2, data=payload, timeout=20, verify=False)
    except Exception as e:
        return None, f"GetLoginData request failed ({type(e).__name__}: {e})"
    if r2.status_code != 200:
        return None, f"GetLoginData refused: HTTP {r2.status_code}"
    try:
        d = pb_decode(r2.content)
    except Exception as e:
        return None, f"GetLoginData answer is not protobuf ({e})"
    online = _text(_first(d, 14))
    chat = _text(_first(d, 32)) or online
    if not online or ":" not in online:
        return None, f"GetLoginData has no server address ({list(d)})"
    return {
        "uid": str(acc), "token": token, "key": bytes(key), "iv": bytes(iv), "timestamp": int(ts), "release": str(release),
        "client_version": client_version, "url": url.rstrip("/"),
        "region": _text(_first(res, 2)) or region_name,
        "online": online, "chat": chat, "name": _text(_first(d, 4)) or str(acc),
        "clan_id": _first(d, 20) or 0, "clan_data": _text(_first(d, 55)) or "",
    }, ""


# =====================================================================================================
#  LOOK & FEEL  (how the bot talks inside the game chat)
#    * one message per event, never more than 4 short lines (the game chat cuts long text)
#    * coloured header + icon, the important thing in white, details in grey
#    * pink = music · cyan = info · green = done · yellow = warning · red = problem
# =====================================================================================================
class ui:
    PINK, CYAN, GREEN, YELLOW, RED = "[FF4DA6]", "[00E5FF]", "[39FF88]", "[FFC857]", "[FF5C5C]"
    WHITE, GREY = "[FFFFFF]", "[9AA0A6]"
    BRAND = "SA9R MUSIC"

    @staticmethod
    def clip(text, n):
        text = re.sub(r"\s+", " ", str(text)).strip()
        return text if len(text) <= n else text[: n - 1] + "…"

    _TR = str.maketrans({"▸": ">", "▰": "#", "▱": "-", "·": "|", "…": "...", "＋": "+", "≡": "=", "→": "->"})

    @staticmethod
    def msg(icon, title, color, *lines):
        """Same look as the working bot: every line starts with [b][c][colour]; plain characters only."""
        out = [f"[b][c]{color}{title}"]
        for l in lines:
            if l:
                out.append("[b][c]" + re.sub(r"^(?:\[[bBcC]\])+", "", l))
        return "\n".join(out).translate(ui._TR)

    @staticmethod
    def mmss(sec):
        sec = max(0, int(sec))
        return f"{sec // 60}:{sec % 60:02d}"

    @staticmethod
    def bar(pos, total, width=12):
        if not total:
            return "-" * width
        n = min(width, int(width * pos / total))
        return "#" * n + "-" * (width - n)

    # ---- cards
    @classmethod
    def online(cls, name):
        return cls.msg("", f"{cls.BRAND} IS ONLINE", cls.GREEN, f"[c]{cls.WHITE}{cls.clip(name, 28)}",
                       f"[c]{cls.GREY}send  help  for the commands")

    @classmethod
    def connecting(cls, code):
        return cls.msg("", "COMING", cls.CYAN, f"[c]{cls.WHITE}squad {code}", f"[c]{cls.GREY}reading the squad info...")

    @classmethod
    def connected(cls, code):
        return cls.msg("", "CONNECTED", cls.GREEN, f"[c]{cls.WHITE}squad {code}  ·  now solo",
                       f"[c]{cls.GREY}I stay in the voice room")

    @classmethod
    def now_playing(cls, title, pos, total, vol, state):
        icon = ""
        head = {"playing": "NOW PLAYING", "paused": "PAUSED", "loading": "LOADING"}.get(state, "NOW PLAYING")
        if state == "loading" or not total:
            line = f"[c]{cls.GREY}getting the song ready..."
        else:
            line = f"[c]{cls.CYAN}{cls.bar(pos, total)}  {cls.GREY}{cls.mmss(pos)} / {cls.mmss(total)}  ·  vol {vol}"
        return cls.msg(icon, head, cls.PINK, f"[c]{cls.WHITE}{cls.clip(title, 34)}", line)

    @classmethod
    def queued(cls, title, n):
        return cls.msg("", "ADDED TO QUEUE", cls.CYAN, f"[c]{cls.WHITE}{cls.clip(title, 34)}", f"[c]{cls.GREY}position {n}")

    @classmethod
    def queue_list(cls, items):
        if not items:
            return cls.msg("", "QUEUE", cls.CYAN, f"[c]{cls.GREY}empty  -  q <song> adds one")
        rows = [f"[c]{cls.WHITE}{i}. {cls.GREY}{cls.clip(t, 30)}" for i, t in enumerate(items[:6], 1)]
        return cls.msg("", f"QUEUE  ({len(items)})", cls.CYAN, *rows)

    @classmethod
    def simple(cls, icon, title, text, color=None):
        return cls.msg(icon, title, color or cls.GREEN, f"[c]{cls.WHITE}{cls.clip(text, 40)}")

    @classmethod
    def error(cls, text, hint=""):
        return cls.msg("", "OOPS", cls.RED, f"[c]{cls.WHITE}{cls.clip(text, 40)}",
                       f"[c]{cls.GREY}{cls.clip(hint, 40)}" if hint else "")

    @classmethod
    def stopped(cls, reason):
        return cls.msg("", "MUSIC STOPPED", cls.YELLOW, f"[c]{cls.WHITE}{cls.clip(reason, 40)}",
                       f"[c]{cls.GREY}send  m <squad code>  to start again")

    @classmethod
    def help_card(cls):
        """-> list of messages, same layout as the working bot: a coloured command, then  -> what it does"""
        def cmd(c, d):
            return f"[b][c][FFFF00]{c}\n[b][c][E0FFFF]-> {d}\n"
        m0 = f"[b][c]{cls.PINK}SA9R MUSIC\n\n[b][c]{cls.CYAN}اوامر البوت :\n\n[b][c]{cls.GREY}ارسلها لي في الخاص"
        m1 = ("[b][c][FFC857]الدخول والتشغيل :\n\n"
              + cmd("m <كود السكواد>", "ادخل سكوادك وانتظر (اسم الاغنية اختياري)")
              + "\n" + cmd("p <اسم اغنية او رابط>", "تشغيل فوري")
              + "\n" + cmd("q <اسم اغنية>", "اضافة للقائمة"))
        m2 = ("[b][c][FFC857]التحكم :\n\n"
              + cmd("skip", "الاغنية التالية")
              + "\n" + cmd("pause  /  resume", "ايقاف مؤقت / متابعة")
              + "\n" + cmd("vol 80", "مستوى الصوت من 1 الى 300"))
        m3 = ("[b][c][FFC857]معلومات :\n\n"
              + cmd("np", "الاغنية الحالية")
              + "\n" + cmd("list", "قائمة الانتظار")
              + "\n" + cmd("leave", "خروج البوت"))
        return [m0, m1, m2, m3]


# =====================================================================================================
#  THE MUSIC HUB
#   "come" = 1. join the owner's squad (code or invite)   2. read the squad info (the voice room id)
#            3. start the player (it joins that voice room)   4. leave the squad -> SOLO, still connected
#   The player stops by itself when the voice room disappears (squad started a match / disbanded).
# =====================================================================================================
IDLE_SNAP = {"seq": 0, "state": "ready", "title": "", "channel": "", "thumb": "", "url": "", "pos": 0, "total": 0, "vol": 100,
             "repeat": False, "autoplay": True, "queue": [], "error": "", "ts": 0}


class MusicHub:
    def __init__(self, get_uid, owner_uid, say, join, leave):
        self.get_uid, self.owner = get_uid, str(owner_uid)
        self.say, self.join, self.leave = say, join, leave        # async callbacks supplied by the bot
        self.region_id = self.squad_owner = self.squad_code = None
        self.proc = None
        self._ready, self._info = asyncio.Event(), asyncio.Event()
        self._lock = asyncio.Lock()
        self._stopping = False
        self.code, self.busy, self.error = None, False, ""      # for the website
        self.origin = "chat"                                    # who gave the last order: "chat" (game) or "web"
        self._quiet_until = 0.0
        self.snap, self.snap_at, self.cmd_sent = dict(IDLE_SNAP), 0.0, 0
        self.prefs = {"vol": 100, "repeat": False, "autoplay": True}   # survive a change of squad

    # ---- squad info arrives on the ONLINE socket as a 0500 frame (field 5 -> 17 = voice room id)
    def feed(self, frame):
        try:
            if len(frame) < 8 or frame[:2].hex() != "0500":
                return
            top = pb_decode(frame[5:])
            f5 = _first(top, 5)
            if not isinstance(f5, (bytes, bytearray)):
                return
            sub = pb_decode(bytes(f5))
            region_id = _first(sub, 17)
            if not isinstance(region_id, int) or region_id <= 0:
                return
            owner_id = _first(sub, 1)
            self.region_id = region_id
            self.squad_owner = owner_id if isinstance(owner_id, int) else None
            self.squad_code = _text(_first(sub, 8))
            log("HUB", f"squad info: voice room={region_id} owner={owner_id} code={self.squad_code}")
            self._info.set()
        except Exception as e:
            noisy("HUB", "feed", f"frame ignored: {type(e).__name__}: {e}", first=2, every=500)

    def _fail(self, text):
        self.error = text

    def _chatty(self):
        """cards in the game chat only for orders given IN the game chat (the website has its own screen)"""
        return self.origin == "chat" and time.time() >= self._quiet_until

    async def come(self, code=None, song=None, origin="chat"):
        self.busy, self.error, self.origin = True, "", origin
        if code:
            self.code = code
        try:
            await self._come(code, song)
        finally:
            self.busy = False

    async def _come(self, code=None, song=None):
        async with self._lock:
            await self._stop_player()
            self.region_id = None
            self._info.clear()
            self._ready.clear()
            if code:
                if self._chatty():
                    await self.say(ui.connecting(code))
                try:
                    await self.join(code)
                except Exception as e:
                    log_err("HUB", e, "join failed")
                    self._fail("Could not send the join request, is the bot online?")
                    await self.say(ui.error("could not send the join request", "is the bot online?"))
                    return
            try:
                await asyncio.wait_for(self._info.wait(), 15)
            except asyncio.TimeoutError:
                log("HUB", "no squad info within 15 s")
                self._fail("Could not read the squad: wrong code, squad is full, or it is already in a match")
                await self.say(ui.error("could not read the squad", "wrong code, squad full, or already in a match"))
                await self._safe_leave()
                return
            self.code = code or self.squad_code or self.code
            if not await self._spawn(song):
                await self._safe_leave()
                return
            try:
                await asyncio.wait_for(self._ready.wait(), 40)
            except asyncio.TimeoutError:
                self._fail("The voice room did not answer, try again in a few seconds")
                await self.say(ui.error("the voice room did not answer", "try again in a few seconds"))
                await self._stop_player()
                await self._safe_leave()
                return
            await asyncio.sleep(0.5)
            await self._safe_leave()                         # solo - the voice connection stays
            self._apply_prefs()
            if self._chatty():
                await self.say(ui.connected(code or self.squad_code or "squad"))

    def _apply_prefs(self):
        """a new player starts with defaults: give it back the volume / repeat / autoplay the user chose"""
        self._quiet_until = time.time() + 3
        p = self.prefs
        if p["vol"] != 100:
            self.command("vol", str(p["vol"]))
        if p["repeat"]:
            self.command("repeat", "on")
        if not p["autoplay"]:
            self.command("autoplay", "off")

    async def _safe_leave(self):
        try:
            await self.leave()
        except Exception as e:
            log_err("HUB", e, "leave squad failed")

    async def _spawn(self, song):
        args = [sys.executable, "-u", "voice_worker.py", str(self.get_uid()), str(self.region_id),
                str(self.owner)] + ([song] if song else [])
        log("HUB", "starting the player: " + " ".join(args[2:]))
        self.snap, self.snap_at, self.cmd_sent = dict(IDLE_SNAP), 0.0, 0
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *args, cwd=os.path.join(LIBS_DIR, "music"), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, limit=1 << 20,
                env={**os.environ, "MUSIC_OWNER_UID": self.owner, "SQUAD_OWNER": str(self.squad_owner or self.owner),
                     "MUSIC_QUIET": "1", "PYTHONIOENCODING": "utf-8"})
        except Exception as e:
            log_err("HUB", e, "cannot start voice_worker.py")
            self._fail("Could not start the player")
            await self.say(ui.error("could not start the player", "see bot_full.log"))
            return False
        self._stopping = False
        asyncio.create_task(self._watch(self.proc))
        return True

    async def _watch(self, proc):
        ended = False
        try:
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip()
                if not line:
                    continue
                if line.startswith("[MUSIC:SNAP]"):             # one per second: only for the website, never logged
                    self._on_snap(line[12:].strip())
                    continue
                log("VOICE", line[:400])
                if not line.startswith("[MUSIC:"):
                    continue
                tag, _, text = line[7:].partition("]")
                text = text.strip()
                chatty = self._chatty()
                if tag == "READY":
                    self.error = ""
                    self._ready.set()
                elif tag == "NOW" and chatty:
                    p = (text.split("\t") + ["", "0", "0", "100", "playing"])[:5]
                    await self.say(ui.now_playing(p[0], float(p[1] or 0), float(p[2] or 0), p[3], p[4]))
                elif tag == "QUEUED" and chatty:
                    t, _, n = text.partition("\t")
                    await self.say(ui.queued(t, n or "?"))
                elif tag == "LIST" and chatty:
                    await self.say(ui.queue_list([x for x in text.split("\t") if x]))
                elif tag == "PAUSED" and chatty:
                    await self.say(ui.simple("", "PAUSED", "send  resume  to continue", ui.YELLOW))
                elif tag == "RESUMED" and chatty:
                    await self.say(ui.simple("", "RESUMED", "back to the music"))
                elif tag == "VOL" and chatty:
                    await self.say(ui.simple("", "VOLUME", f"{text} %", ui.CYAN))
                elif tag == "ERR":
                    if chatty:
                        await self.say(ui.error(text))
                elif tag == "FAIL":
                    self.error = text[:120]
                    await self.say(ui.error(text, "see bot_full.log"))
                elif tag == "END":
                    ended = True
                    self.snap = dict(IDLE_SNAP)
                    if text != "left" and not self._stopping:
                        await self.say(ui.stopped("the squad left the lobby" if "voice" in text else text))
        except Exception as e:
            log_err("HUB", e, "player watch")
        finally:
            log("HUB", f"player ended (code {proc.returncode})")
            if proc is self.proc:
                self.proc = None
                self.snap = dict(IDLE_SNAP)
                if not ended and not self._stopping:
                    await self.say(ui.stopped("the player stopped - see bot_full.log"))

    def _on_snap(self, text):
        try:
            d = json.loads(text)
        except Exception:
            return
        if isinstance(d, dict):
            self.snap, self.snap_at = d, time.time()

    def alive(self):
        return self.proc is not None and self.proc.returncode is None

    def _remember(self, verb, arg):
        a = arg.strip().lower()
        if verb == "vol" and a.isdigit():
            self.prefs["vol"] = max(1, min(300, int(a)))
        elif verb in ("repeat", "autoplay"):
            self.prefs[verb] = (a in ("on", "1", "true")) if a else (not self.prefs[verb])

    def command(self, verb, arg="", origin=None):
        if not self.alive() or self.proc.stdin is None:
            return False
        if origin:
            self.origin = origin
        arg = str(arg).replace("\r", " ").replace("\n", " ")
        try:
            self.proc.stdin.write((f"{verb} {arg}".strip() + "\n").encode("utf-8"))
            self.cmd_sent += 1
            self._remember(verb, arg)
            return True
        except Exception as e:
            log_err("HUB", e, "command write")
            return False

    async def command_wait(self, verb, arg="", origin="web", timeout=2.5):
        """send an order and wait (a moment) until the player's next snapshot shows it was carried out"""
        if not self.command(verb, arg, origin):
            return False
        target, t0 = self.cmd_sent, time.time()
        while time.time() - t0 < timeout and self.alive():
            if self.snap.get("seq", 0) >= target and self.snap_at >= t0:
                break
            await asyncio.sleep(0.05)
        return True

    async def _stop_player(self):
        self._stopping = True
        self.snap = dict(IDLE_SNAP)
        p, self.proc = self.proc, None
        if p is not None and p.returncode is None:
            try:
                p.stdin.write(b"quit\n")
            except Exception:
                pass
            try:
                await asyncio.wait_for(p.wait(), timeout=4)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    async def stop(self):
        await self._stop_player()
        self.region_id = None
        self.code = None


# =====================================================================================================
#  HELPER MODULES  (packet builders of the game; embedded at the bottom of this file, unpacked once)
# =====================================================================================================
class L:                      # filled by load_libs()
    pass


def unpack_libs():
    sig = hashlib.sha1(LIBS_B64.encode()).hexdigest()
    stamp = os.path.join(LIBS_DIR, ".sig")
    try:
        if open(stamp).read() == sig:
            return
    except Exception:
        pass
    import shutil
    shutil.rmtree(LIBS_DIR, ignore_errors=True)
    os.makedirs(LIBS_DIR, exist_ok=True)
    data = zlib.decompress(base64.b64decode(LIBS_B64))
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as t:
        try:
            t.extractall(LIBS_DIR, filter="data")
        except TypeError:                       # python < 3.12 has no filter argument
            t.extractall(LIBS_DIR)
    open(stamp, "w").write(sig)
    log("SETUP", f"helper modules unpacked to {LIBS_DIR}")


def load_libs():
    unpack_libs()
    if LIBS_DIR not in sys.path:
        sys.path.insert(0, LIBS_DIR)
    import PACKYR, core_lib
    L.join, L.exit, L.auth_clan, L.decode_packet = PACKYR.GenJoinSquadsPacket, PACKYR.ExiT, PACKYR.AuthClan, PACKYR.DeCode_PackEt
    L.enc_uid, L.enc_aes = PACKYR.EnC_Uid, PACKYR.EnC_AEs
    L.auth_token, L.decode_whisper, L.send_msg = core_lib.BuildAuthToken, core_lib.DecodeWhisperMessage, core_lib.SEndMsG
    L.split, L.split_buf, L.keep_alive = core_lib.split_packets, core_lib.split_packets_buffered, core_lib.send_keep_alive
    L.dig, L.accept_invite = core_lib.dig, core_lib.internal_acpt
    L.auth_chat = PACKYR.AutH_Chat


# =====================================================================================================
#  THE BOT
# =====================================================================================================
ALIASES = {"m": "come", "come": "come", "join": "come", "p": "play", "play": "play", "q": "queue", "queue": "queue",
           "add": "queue", "skip": "skip", "next": "skip", "pause": "pause", "stop": "pause", "resume": "resume",
           "continue": "resume", "vol": "vol", "volume": "vol", "np": "np", "now": "np", "list": "list",
           "leave": "leave", "bye": "leave", "disconnect": "leave", "help": "help", "h": "help", "?": "help"}


class Bot:
    def __init__(self, session, owner_uid=None, slot=None):
        self.s = session
        self.owner = str(owner_uid) if owner_uid else ""     # game chat control: only the first (own) account has one
        self.slot = slot
        self.key, self.iv = session["key"], session["iv"]
        self.chat_w = self.online_w = None
        self.lock = asyncio.Lock()
        self.last_send = 0.0
        self.last_cmd = ("", 0.0)
        self.invite_cool = 0.0
        self.reply_to = (2, None)          # (chat type, chat id) the last owner command came from
        self.chat_joined = None            # (squad owner, voice room) whose squad chat we joined
        self.hub = MusicHub(lambda: self.s["uid"], self.owner or "0", self.say, self.join_squad, self.leave_squad)

    # ---------------------------------------------------------------- sending
    async def send_chat(self, text, tries=3):
        if not self.owner:
            return False                                   # customers' accounts never write to the game chat
        async with self.lock:
            wait = 0.4 - (time.time() - self.last_send)
            if wait > 0:
                await asyncio.sleep(wait)
            for n in range(tries):
                try:
                    if not self.chat_w:
                        raise ConnectionError("chat socket not ready")
                    ctype, cid = self.reply_to
                    if ctype not in (0, 1) or not cid or (ctype == 0 and not self.chat_joined):
                        ctype, cid = 2, self.owner                     # private chat is always possible
                    pkt = await L.send_msg(ctype, text, self.owner, cid, self.key, self.iv)
                    self.chat_w.write(pkt)
                    await self.chat_w.drain()
                    self.last_send = time.time()
                    preview = re.sub(r"\[(?:[0-9A-Fa-f]{6}|[bBcC])\]", "", text).strip().replace("\n", " | ")
                    print(f"[TX] {preview[:60]}")
                    return True
                except Exception as e:
                    if n == tries - 1:
                        log_err("TX", e, "message not sent")
                    else:
                        await asyncio.sleep(0.3)
            self.last_send = time.time()
            return False

    async def say(self, text):
        return await self.send_chat(text)

    async def send_online(self, pkt):
        if not self.online_w:
            raise ConnectionError("online socket not ready")
        self.online_w.write(pkt)
        await self.online_w.drain()

    async def join_squad(self, code):
        await self.send_online(await L.join(code, self.key, self.iv))

    async def leave_squad(self):
        self.chat_joined = None
        if self.reply_to[0] == 0:
            self.reply_to = (2, None)                       # the squad chat is gone -> answer privately
        await self.send_online(await L.exit(None, self.key, self.iv))

    async def join_squad_chat(self):
        """Once the bot is inside a squad, enter that squad's chat so it can read and answer messages there."""
        h = self.hub
        if not self.owner or not (h.squad_owner and h.region_id):
            return
        key = (h.squad_owner, h.region_id)
        if key == self.chat_joined or not self.chat_w:
            return
        self.chat_joined = key
        self.chat_w.write(await L.auth_chat(3, h.squad_owner, h.region_id, self.key, self.iv))
        await self.chat_w.drain()
        log("CHAT", f"joined the squad chat {key}")

    # ---------------------------------------------------------------- commands (owner only)
    async def on_text(self, text):
        if self.slot is not None and self.slot.lease:
            await self.say(ui.error("this account is in use on the website right now"))
            return
        text = text.strip()
        now = time.time()
        if text == self.last_cmd[0] and now - self.last_cmd[1] < 1.0:
            return                                              # the game sometimes delivers a message twice
        self.last_cmd = (text, now)
        body = text.lstrip("@!/. ").strip()
        if not body:
            return
        verb, _, arg = body.partition(" ")
        cmd, arg = ALIASES.get(verb.lower()), arg.strip()
        if cmd is None:
            await self.say(ui.error(f"unknown command: {verb[:14]}", "send  help"))
            return
        hub = self.hub
        if cmd == "help":
            for card in ui.help_card():
                await self.say(card)
        elif cmd == "come":
            code, _, song = arg.partition(" ")
            if not code.isdigit():
                await self.say(ui.error("send the squad code", "example:  m 7009229"))
                return
            asyncio.create_task(self._guard(hub.come(code, song.strip() or None, origin="chat")))
        elif cmd == "leave":
            await hub.stop()
            try:
                await self.leave_squad()
            except Exception:
                pass
            await self.say(ui.simple("", "DISCONNECTED", "send  m <squad code>  to call me again", ui.YELLOW))
        else:
            if not hub.alive():
                await self.say(ui.error("I am not in a voice room", "send  m <squad code>  first"))
                return
            if cmd in ("play", "queue") and not arg:
                await self.say(ui.error("tell me the song", f"{'p' if cmd == 'play' else 'q'} <song or link>"))
            elif cmd == "vol":
                if not arg.isdigit():
                    await self.say(ui.error("volume is a number", "vol 80   (1 - 300)"))
                else:
                    hub.command("vol", arg, origin="chat")
            else:
                hub.command(cmd, arg, origin="chat")

    async def _guard(self, coro):
        try:
            await coro
        except Exception as e:
            log_err("COMMAND", e)
            await self.say(ui.error("something went wrong", "see bot_full.log"))

    async def on_chat_packet(self, data):
        if not self.owner:
            return
        try:
            response = await L.decode_whisper(data.hex()[10:])
            sender, text = str(response.Data.uid), response.Data.msg
            ctype, cid = int(response.Data.chat_type), int(response.Data.Chat_ID)
        except Exception as e:
            noisy("CHAT", "decode", f"message decode error: {type(e).__name__}: {e}", first=3, every=100)
            return
        if sender == str(self.s["uid"]) and not text.strip():
            # the server's answer to a message WE sent: Chat_ID carries an error code
            noisy("CHAT", "refused", f"the server REFUSED a message we sent (chat type {ctype}, code {cid}). "
                  f"For private chat this means the owner {self.owner} is not really the bot's friend yet: "
                  f"accept the friend request from {self.s['uid']} in the game (or add it yourself).", first=3, every=50)
            return
        if sender in ("0", "", self.s["uid"]) or not text.strip():
            return
        print(f"[RX] {sender} (chat type {ctype}): {text[:60]}")
        if sender != str(self.owner):
            noisy("CHAT", "stranger", f"ignored a message from {sender} (the owner is {self.owner})", first=5, every=50)
            return                                              # a private bot: strangers get no answer
        self.reply_to = (ctype, cid)                            # answer in the same chat the command came from
        await self.on_text(text)

    # ---------------------------------------------------------------- the two game sockets
    async def chat_loop(self, ready):
        s = self.s
        ip, port = s["chat"].split(":")
        auth = L.auth_token(s["uid"], s["token"], s["timestamp"], self.key, self.iv, mode="chat")
        fails = 0
        while True:
            t0, writer = time.time(), None
            try:
                reader, writer = await asyncio.open_connection(ip, int(port), limit=65536)
                self.chat_w = writer
                self.chat_joined = None
                writer.write(bytes.fromhex(auth))
                await writer.drain()
                ready.set()
                if s["clan_id"]:
                    writer.write(await L.auth_clan(s["clan_id"], s["clan_data"], self.key, self.iv))
                    await writer.drain()
                if self.hub.alive() and self.hub.squad_owner and self.hub.region_id:     # the server drops this socket every
                    try:                                                                  # few minutes: get back into the chat
                        await self.join_squad_chat()
                    except Exception as e:
                        log_err("CHAT", e, "could not re-join the squad chat")
                queue = []
                while True:
                    if not queue:
                        raw = await reader.read(65536)
                        if not raw:
                            noisy("CHAT", "closed", f"server closed the chat connection after {time.time() - t0:.0f}s (normal, reconnecting)", first=2, every=40)
                            break
                        queue = L.split(raw)
                    data = queue.pop(0)
                    noisy("CHAT", data[:2].hex(), f"< {data[:2].hex()} {len(data)}B {data[:40].hex() if len(data) < 60 else ''}", first=4, every=500)
                    if data.hex().startswith("1200"):
                        await self.on_chat_packet(data)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log_err("CHAT", e)
            finally:
                if writer:
                    try:
                        writer.close()
                    except Exception:
                        pass
                self.chat_w = None
            fails = 0 if time.time() - t0 > 30 else fails + 1
            if fails >= 60:
                raise ConnectionError("chat server keeps closing the connection")
            await asyncio.sleep(min(0.5 + fails * 0.5, 5))

    async def online_loop(self):
        s = self.s
        ip, port = s["online"].split(":")
        auth = L.auth_token(s["uid"], s["token"], s["timestamp"], self.key, self.iv, mode="online")
        fails = 0
        while True:
            t0, writer = time.time(), None
            try:
                reader, writer = await asyncio.open_connection(ip, int(port), limit=65536)
                self.online_w = writer
                writer.write(bytes.fromhex(auth))
                await writer.drain()
                queue, buf = [], b""
                while True:
                    while not queue:
                        raw = await reader.read(65536)
                        if not raw:
                            log("ONLINE", f"server closed the connection after {time.time() - t0:.1f}s")
                            break
                        queue, buf = L.split_buf(buf + raw)
                    if not queue:
                        break
                    frame = queue.pop(0)
                    op = frame[:2].hex()
                    noisy("ONLINE", op, f"< {op} {len(frame)}B {frame.hex() if len(frame) < 60 else ''}")
                    self.hub.feed(frame)
                    if op == "0500":
                        try:
                            await self.join_squad_chat()
                        except Exception as e:
                            log_err("CHAT", e, "could not join the squad chat")
                    if op == "0500" and len(frame) > 50:
                        await self.maybe_invite(frame)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log_err("ONLINE", e)
            finally:
                if writer:
                    try:
                        writer.close()
                    except Exception:
                        pass
                self.online_w = None
            fails = 0 if time.time() - t0 > 30 else fails + 1
            if fails >= 60:
                raise ConnectionError("online server keeps closing the connection")
            await asyncio.sleep(min(0.5 + fails * 0.5, 5))

    async def maybe_invite(self, frame):
        """The owner invites the bot: accept, then do the same as for a squad code."""
        if not self.owner:
            return
        try:
            packet = json.loads(await L.decode_packet(frame.hex()[10:]))
            d5 = L.dig(packet, "5", "data")
            invite_uid = L.dig(d5, "2", "data", "1", "data")
            squad_owner = L.dig(d5, "1", "data")
            squad_code = L.dig(d5, "8", "data")
            if not (invite_uid and squad_owner and squad_code):
                return
            if str(self.owner) not in (str(invite_uid), str(squad_owner)):
                log("ONLINE", f"invite from {invite_uid} ignored (not the owner)")
                return
            if time.time() < self.invite_cool:
                return
            self.invite_cool = time.time() + 25
            print(f"[ONLINE] invite from the owner -> coming")
            await self.send_online(await L.accept_invite(squad_owner, squad_code, self.key, self.iv))
            asyncio.create_task(self._guard(self.hub.come(None, None, origin="chat")))
        except Exception as e:
            noisy("ONLINE", "invite", f"invite check failed: {type(e).__name__}: {e}", first=3, every=100)

    async def keep_alive(self):
        while True:
            await asyncio.sleep(60)
            try:
                if self.online_w:
                    self.online_w.write(L.keep_alive(self.key, self.iv))
                    await self.online_w.drain()
            except Exception as e:
                log("KEEPALIVE", f"{type(e).__name__}: {e}")

    # ---------------------------------------------------------------- start-up extras
    async def friend_request(self):
        """The owner must be a friend of the bot to send it private messages -> ask on every start."""
        s = self.s
        for attempt in range(1, 5):
            try:
                enc_uid = await L.enc_uid(self.owner, Tp="Uid")
                data = bytes.fromhex(await L.enc_aes(f"08a7c4839f1e10{enc_uid}"))
                headers = {"X-Unity-Version": "2018.4.12f1", "ReleaseVersion": s["release"],
                           "Content-Type": "application/x-www-form-urlencoded", "X-GA": "v1 1",
                           "Authorization": f"Bearer {s['token']}",
                           "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 9; ASUS_Z01QD Build/PI)",
                           "Connection": "Keep-Alive", "Accept-Encoding": "gzip"}
                r = await asyncio.to_thread(lambda: requests.post(s["url"] + "/RequestAddingFriend", headers=headers,
                                                                  data=data, verify=False, timeout=12))
                log("FRIEND", f"request to {self.owner}: HTTP {r.status_code} {r.text[:120]!r}")
                if r.status_code == 200:
                    print(f"[FRIEND] friend request sent to {self.owner}")
                    return
                if "DUPLICATE" in r.text.upper() or "ALREADY" in r.text.upper():
                    print(f"[FRIEND] already friends with {self.owner}")
                    return
            except Exception as e:
                log_err("FRIEND", e)
            await asyncio.sleep(5)
        print("[FRIEND] could not send the friend request (see bot_full.log)")

    async def run(self):
        ready = asyncio.Event()
        chat = asyncio.create_task(self.chat_loop(ready))
        await ready.wait()
        await asyncio.sleep(1.0)
        online = asyncio.create_task(self.online_loop())
        extra = [asyncio.create_task(self.keep_alive())]
        if self.owner:
            extra.append(asyncio.create_task(self.friend_request()))

        async def hello():
            await asyncio.sleep(5)
            await self.say(ui.online(self.s["name"]))
        if self.owner:
            extra.append(asyncio.create_task(hello()))
        print(f"[BOT] online as {self.s['name']} ({self.s['uid']}) | server {self.s['url']} | release {self.s['release']}")
        if self.owner:
            print(f"[BOT] send  help  to the bot from uid {self.owner} (it must be your friend)")
        try:
            await asyncio.gather(chat, online)
        finally:
            for t in (chat, online, *extra):
                t.cancel()
            await self.hub.stop()


# =====================================================================================================
#  WEBSITE  +  KEYS  +  TELEGRAM BOT
#     * the site is served by this same program (open  http://<phone ip>:<web_port>  in a browser)
#     * every visitor needs a KEY (coupon). The key's time starts at its first login.
#     * the Telegram bot (admin only) creates / lists / deletes the keys.
# =====================================================================================================
import secrets as _secrets
import socket as _socket

KEYS_PATH = os.path.join(HERE, "keys.json")


class KeyStore:
    ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

    def __init__(self, path=KEYS_PATH):
        self.path, self.data = path, {}
        try:
            self.data = json.load(open(path, encoding="utf-8"))
        except Exception:
            self.data = {}

    def save(self):
        try:
            secure_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=1))
        except Exception as e:
            log_err("KEYS", e, "could not save keys.json")

    @staticmethod
    def norm(k):
        return re.sub(r"\s+", "", str(k or "")).upper()

    def create(self, seconds, note=""):
        while True:
            k = "SA9R-" + "-".join("".join(_secrets.choice(self.ALPHA) for _ in range(4)) for _ in range(3))
            if k not in self.data:
                break
        self.data[k] = {"seconds": int(seconds), "created": int(time.time()), "activated": None, "expires": None, "note": note}
        self.save()
        return k

    def remaining(self, k):
        """seconds left; None = never used yet; <=0 = expired"""
        e = self.data.get(k)
        if not e:
            return -1
        if not e["expires"]:
            return None
        return e["expires"] - time.time()

    def status(self, k):
        r = self.remaining(k)
        return "unused" if r is None else ("expired" if r <= 0 else "active")

    def use(self, key):
        """-> (key, seconds_left, error)  - the first use starts the clock"""
        k = self.norm(key)
        e = self.data.get(k)
        if not e:
            return None, 0, "Invalid key"
        if not e["expires"]:
            e["activated"] = int(time.time())
            e["expires"] = e["activated"] + e["seconds"]
            self.save()
        left = e["expires"] - time.time()
        if left <= 0:
            return None, 0, "This key has expired"
        return k, left, ""

    def delete(self, key):
        k = self.norm(key)
        if k in self.data:
            del self.data[k]
            self.save()
            return True
        return False


KEYS = KeyStore()


def parse_duration(text):
    """'30m' '12h' '1d' '2w' (a bare number = days)  ->  seconds, or None"""
    m = re.fullmatch(r"\s*(\d+)\s*([mhdw]?)\s*", str(text or "").lower())
    if not m:
        return None
    n, u = int(m.group(1)), m.group(2) or "d"
    sec = n * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[u]
    return sec if 60 <= sec <= 3650 * 86400 else None


def _ar_count(n, one, two, few, many):
    if n == 1:
        return one
    if n == 2:
        return two
    return f"{n} {few if 3 <= n <= 10 else many}"


def fmt_span(sec):
    sec = int(max(0, sec))
    d, h, m = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    parts = []
    if d:
        parts.append(_ar_count(d, "يوم", "يومان", "أيام", "يوماً"))
    if h:
        parts.append(_ar_count(h, "ساعة", "ساعتان", "ساعات", "ساعة"))
    if m and not d:
        parts.append(_ar_count(m, "دقيقة", "دقيقتان", "دقائق", "دقيقة"))
    return " و ".join(parts) or "أقل من دقيقة"


# =====================================================================================================
#  ACCOUNTS POOL  +  SESSIONS  +  RATE LIMITS
#     * accounts are added from the Telegram bot (or the owner panel) and stored in accounts.json
#     * every key (coupon) borrows ONE free account while it is used; an account that does nothing for
#       3 minutes (no song) is released and becomes available again
#     * when no account is free, the user waits in a queue and is told as soon as one is ready
# =====================================================================================================
ACCOUNTS_PATH = os.path.join(HERE, "accounts.json")
OWNER_SECRET_PATH = os.path.join(HERE, "owner_secret.txt")
IDLE_LIMIT = 180                 # seconds without a song -> the account goes back to the pool
MAX_WAIT = 60                    # people allowed in the waiting line
SESSION_IDLE = 12 * 3600         # a browser session ends after 12 h without any request


def secure_write(path, text):
    """write a file that only this user can read (accounts / keys contain secrets)"""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


class AccountStore:
    def __init__(self, path=ACCOUNTS_PATH):
        self.path, self.data, self.fresh = path, {}, not os.path.exists(path)
        try:
            self.data = json.load(open(path, encoding="utf-8"))
        except Exception:
            self.data = {}

    def save(self):
        try:
            secure_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=1))
        except Exception as e:
            log_err("ACCOUNTS", e, "could not save accounts.json")

    def add(self, account_uid, password, label="", region_=None, ctl=False):
        account_uid = re.sub(r"\D", "", str(account_uid))
        if not 5 <= len(account_uid) <= 16 or not str(password).strip():
            return None, "A game uid (numbers) and the password are required"
        for aid, e in self.data.items():
            if e["uid"] == account_uid:                       # same uid again = new password / label
                e["pw"], e["label"] = str(password).strip(), (label or e.get("label", ""))[:30]
                e["enabled"] = True
                self.save()
                return aid, "updated"
        n = 1 + max([int(a[1:]) for a in self.data if a[1:].isdigit()] or [0])
        aid = f"a{n}"
        self.data[aid] = {"uid": account_uid, "pw": str(password).strip(), "label": clean_text(label, 30), "region": region_ or "",
                          "enabled": True, "ctl": bool(ctl), "added": int(time.time())}
        self.save()
        return aid, "added"

    def remove(self, aid):
        if aid in self.data:
            del self.data[aid]
            self.save()
            return True
        return False


ACCOUNTS = AccountStore()


class Slot:
    """one game account that is logged in and waiting to be borrowed"""
    def __init__(self, aid):
        self.id, self.bot, self.task = aid, None, None
        self.status, self.err, self.name = "starting", "", ""
        self.lease, self.lease_since, self.last_act = None, 0.0, 0.0
        self.alerted = False

    def online(self):
        b = self.bot
        return bool(b and b.chat_w and b.online_w)


class Pool:
    def __init__(self):
        self.slots, self.leases, self.waiters, self.notices = {}, {}, [], {}
        self.seen = {}                       # key -> last time its owner talked to the server
        self._login_sem = None
        self.alert = None                    # async callback(text) -> admin notification (Telegram)
        self._alert_at = 0.0

    # ---- keeping the slots in line with accounts.json
    def sync(self):
        for aid, acc in ACCOUNTS.data.items():
            s = self.slots.get(aid)
            if acc.get("enabled", True) and (s is None or s.task is None or s.task.done()):
                s = s or Slot(aid)
                self.slots[aid] = s
                s.task = asyncio.create_task(self._run_slot(s))
        for aid in list(self.slots):
            acc = ACCOUNTS.data.get(aid)
            if not acc or not acc.get("enabled", True):
                asyncio.create_task(self._drop(self.slots.pop(aid)))

    async def _drop(self, slot):
        if slot.lease:
            await self.release(slot, "This account was taken out of service. Press Connect to get another one.")
        if slot.task and not slot.task.done():
            slot.task.cancel()
        if slot.bot:
            try:
                await slot.bot.hub.stop()
            except Exception:
                pass

    async def _run_slot(self, slot):
        delays, fails = [10, 20, 40, 80, 150, 300], 0
        self._login_sem = self._login_sem or asyncio.Semaphore(1)
        while True:
            acc = ACCOUNTS.data.get(slot.id)
            if not acc or not acc.get("enabled", True):
                return
            slot.status = "login"
            async with self._login_sem:                       # one login at a time: gentle with the game servers
                session, why = await asyncio.to_thread(do_login, acc["uid"], acc["pw"], acc.get("region") or region)
                await asyncio.sleep(2)
            if not session:
                fails += 1
                slot.status, slot.err = "login_failed", str(why)[:160]
                log("POOL", f"[{slot.id}] login failed ({fails}): {why}")
                print(f"[POOL] account {slot.id} ({acc['uid']}) login failed, retry soon")
                if fails == 3 and self.alert and not slot.alerted:
                    slot.alerted = True
                    asyncio.create_task(self.alert(f"الحساب {slot.id} ({acc['uid']}) ما قدر يسجل دخول 3 مرات. تأكد من الباسورد: {slot.err[:100]}"))
                await asyncio.sleep(delays[min(fails - 1, len(delays) - 1)])
                continue
            fails, slot.alerted = 0, False
            slot.name = clean_text(session.get("name") or "", 40)
            bot = Bot(session, owner if acc.get("ctl") else None, slot)
            slot.bot, slot.status, slot.err = bot, "online", ""
            print(f"[POOL] account {slot.id} online: {slot.name} ({acc['uid']})")
            self.dispatch()
            run_task = asyncio.create_task(bot.run())
            try:
                done, _ = await asyncio.wait({run_task}, timeout=5 * 3600)       # the login expires: renew every 5 hours
                if not done:
                    for _ in range(60):                                          # never in the middle of a session (30 min at most)
                        if not slot.lease:
                            break
                        await asyncio.sleep(30)
                    run_task.cancel()
                await asyncio.gather(run_task, return_exceptions=True)
                if done and not run_task.cancelled() and run_task.exception():
                    raise run_task.exception()
            except asyncio.CancelledError:
                run_task.cancel()
                raise
            except Exception as e:
                log_err("POOL", e, f"[{slot.id}] bot crashed -> logging in again")
            slot.bot, slot.status = None, "offline"
            await asyncio.sleep(3)

    # ---- borrowing accounts
    def free_slots(self):
        out = [s for s in self.slots.values() if s.online() and s.lease is None and ACCOUNTS.data.get(s.id, {}).get("enabled", True)]
        out.sort(key=lambda s: s.last_act)                  # the one rested longest first
        return out

    def capacity(self):
        return sum(1 for s in self.slots.values() if s.online())

    def slot_of(self, key):
        sid = self.leases.get(key)
        s = self.slots.get(sid) if sid else None
        return s if (s and s.lease == key) else None

    def _assign(self, slot, key):
        slot.lease, slot.lease_since, slot.last_act = key, time.time(), time.time()
        self.leases[key] = slot.id
        if slot.bot:
            slot.bot.hub.prefs = {"vol": 100, "repeat": False, "autoplay": True}
            slot.bot.hub.error = ""
        log("POOL", f"account {slot.id} -> {key}")
        return slot

    def acquire(self, key):
        """-> ('leased', slot) | ('waiting', position) | ('full', None)"""
        s = self.slot_of(key)
        if s:
            return "leased", s
        free = self.free_slots()
        if free and (not self.waiters or self.waiters[0] == key):         # the line has priority
            if key in self.waiters:
                self.waiters.remove(key)
            return "leased", self._assign(free[0], key)
        if key not in self.waiters:
            if len(self.waiters) >= MAX_WAIT:
                return "full", None
            self.waiters.append(key)
            if self.alert and time.time() - self._alert_at > 600:
                self._alert_at = time.time()
                asyncio.create_task(self.alert(f"كل الحسابات مشغولة وفي ناس تنتظر ({len(self.waiters)}). أضف حساب بـ /addacc"))
        return "waiting", self.waiters.index(key) + 1

    def leave_line(self, key):
        if key in self.waiters:
            self.waiters.remove(key)

    def dispatch(self):
        """a free account goes to the first person in the line, who is told by the site"""
        while self.waiters:
            free = self.free_slots()
            if not free:
                return
            key = self.waiters.pop(0)
            if KEYS.remaining(key) is None or KEYS.remaining(key) <= 0 or time.time() - self.seen.get(key, 0) > 120:
                continue                                                  # expired key / the person left the site
            self._assign(free[0], key)
            self.notices[key] = {"type": "ready", "text": "An account is ready. Connect to your squad now.", "t": time.time()}

    async def release(self, slot, reason="", notify=True):
        key, slot.lease = slot.lease, None
        if key:
            self.leases.pop(key, None)
            if notify and reason:
                self.notices[key] = {"type": "ended", "text": reason, "t": time.time()}
            log("POOL", f"account {slot.id} released ({reason or 'by user'})")
        b = slot.bot
        if b:
            try:
                await b.hub.stop()
                await b.leave_squad()
            except Exception:
                pass
            b.hub.prefs = {"vol": 100, "repeat": False, "autoplay": True}
            b.hub.error, b.hub.code = "", None
        slot.last_act = time.time()
        self.dispatch()

    def touch(self, key):
        s = self.slot_of(key)
        if s:
            s.last_act = time.time()

    def pop_notice(self, key):
        n = self.notices.pop(key, None)
        return n if n and time.time() - n["t"] < 900 else None

    def account_info(self, key):
        """what the website shows about the account of this key"""
        s = self.slot_of(key)
        free = len(self.free_slots())
        base = {"free": free, "capacity": self.capacity(), "waiting": len(self.waiters)}
        if s:
            hub = s.bot.hub if s.bot else None
            playing = bool(hub and hub.alive() and hub.snap.get("state") in ("playing", "loading"))
            idle_left = None if (playing or (hub and hub.busy)) else max(0, int(IDLE_LIMIT - (time.time() - s.last_act)))
            return dict(base, status="leased", idle_left=idle_left)
        if key in self.waiters:
            return dict(base, status="waiting", position=self.waiters.index(key) + 1)
        return dict(base, status="none")

    async def janitor(self):
        while True:
            await asyncio.sleep(3)
            try:
                now = time.time()
                self.sync() if int(now) % 15 < 3 else None
                for slot in list(self.slots.values()):
                    key = slot.lease
                    if not key:
                        continue
                    rem = KEYS.remaining(key)
                    if key not in KEYS.data or (rem is not None and rem <= 0):
                        await self.release(slot, "Your key has expired.")
                        continue
                    if not slot.online():
                        await self.release(slot, "The account lost its connection. Press Connect to get another one.")
                        continue
                    hub = slot.bot.hub
                    if hub.busy or (hub.alive() and hub.snap.get("state") in ("playing", "loading")):
                        slot.last_act = now                                # something is happening: not idle
                    elif now - slot.last_act > IDLE_LIMIT:
                        await self.release(slot, "Your session ended after 3 minutes without music. The account was released.")
                self.waiters = [k for k in self.waiters if k in KEYS.data and (KEYS.remaining(k) is None or KEYS.remaining(k) > 0)
                                and now - self.seen.get(k, 0) < 120]
                self.dispatch()
                for k in [k for k, n in self.notices.items() if now - n["t"] > 900]:
                    self.notices.pop(k, None)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log_err("POOL", e, "janitor")


POOL = Pool()


# ------------------------------------------------ browser sessions + rate limits -------------------------
class Sessions:
    def __init__(self):
        self.t = {}

    def create(self, key, ip, is_owner=False):
        mine = sorted([(v["seen"], tk) for tk, v in self.t.items() if v["key"] == key and v["owner"] == is_owner])
        while len(mine) >= (3 if is_owner else 6):                     # a key may be open in a few browsers, not in hundreds
            self.t.pop(mine.pop(0)[1], None)
        tok = _secrets.token_urlsafe(32)
        self.t[tok] = {"key": key, "ip": ip, "created": time.time(), "seen": time.time(), "owner": is_owner}
        return tok

    def get(self, tok, is_owner=False):
        v = self.t.get(str(tok or ""))
        if not v or v["owner"] != is_owner:
            return None
        if time.time() - v["seen"] > (4 * 3600 if is_owner else SESSION_IDLE):
            self.t.pop(tok, None)
            return None
        v["seen"] = time.time()
        return v

    def drop(self, tok):
        self.t.pop(str(tok or ""), None)

    def drop_key(self, key):
        for tk in [tk for tk, v in self.t.items() if v["key"] == key and not v["owner"]]:
            self.t.pop(tk, None)

    def cleanup(self):
        for tk in [tk for tk, v in self.t.items() if time.time() - v["seen"] > SESSION_IDLE]:
            self.t.pop(tk, None)


SESS = Sessions()


class Limiter:
    """sliding-window counters: hit(name, limit, seconds) -> False when the limit is exceeded"""
    def __init__(self):
        self.h, self.n = {}, 0

    def hit(self, name, limit, window):
        now = time.time()
        q = self.h.setdefault(name, [])
        while q and now - q[0] > window:
            q.pop(0)
        if len(q) >= limit:
            return False
        q.append(now)
        self.n += 1
        if self.n % 500 == 0:
            for k in [k for k, v in self.h.items() if not v or now - v[-1] > 3600]:
                self.h.pop(k, None)
        return True

    def count(self, name, window):
        now = time.time()
        return sum(1 for t in self.h.get(name, []) if now - t <= window)


LIM = Limiter()


def owner_password():
    """the owner panel password: the one in the settings, or a random one that is created once"""
    if site_owner_pass:
        return site_owner_pass
    try:
        p = open(OWNER_SECRET_PATH, encoding="utf-8").read().strip()
        if len(p) >= 12:
            return p
    except Exception:
        pass
    p = _secrets.token_urlsafe(15)
    try:
        secure_write(OWNER_SECRET_PATH, p)
    except Exception:
        pass
    return p


def _same(a, b):
    import hmac
    return hmac.compare_digest(hashlib.sha256(str(a).encode()).digest(), hashlib.sha256(str(b).encode()).digest())



# ------------------------------------------------ small helpers ------------------------------------------
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF"
                       "\u2190-\u21FF\u25A0-\u25FF\uFE00-\uFE0F\u200D\u20E3\u2060\u00A9\u00AE\u2122]+")


def clean_text(value, limit=0):
    """no emoji / pictographs in anything the website shows"""
    t = re.sub(r"\s+", " ", _EMOJI_RE.sub(" ", str(value or ""))).strip(" -|")
    return t[:limit] if limit else t


_ALLOWED_HOSTS = ("youtube.com", "youtu.be", "soundcloud.com")


def _safe_url(u):
    """only YouTube / SoundCloud links (the bot must not be used to fetch arbitrary addresses)"""
    try:
        from urllib.parse import urlparse
        p = urlparse(str(u).strip())
        host = (p.hostname or "").lower()
        return p.scheme in ("http", "https") and any(host == h or host.endswith("." + h) for h in _ALLOWED_HOSTS)
    except Exception:
        return False


# ------------------------------------------------ song search (thumbnails) ------------------------------
_search_cache, _search_sem = {}, None
_YTDLP_ARGS = ["--no-warnings", "--geo-bypass", "--force-ipv4", "--socket-timeout", "20", "--retries", "2"]


def _cookie_file_args():
    p = os.path.join(LIBS_DIR, "music", "cookies.txt")
    return ["--cookies", p] if os.path.isfile(p) else []


def _fmt_item(i, vid=None):
    vid = vid or i.get("id")
    url = f"https://www.youtube.com/watch?v={vid}" if vid and len(str(vid)) == 11 else (i.get("webpage_url") or i.get("url") or "")
    if not str(url).startswith("http"):
        return None
    thumb = f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg" if vid and len(str(vid)) == 11 else (i.get("thumbnail") or "")
    return {"id": vid or "", "title": clean_text(i.get("title") or "Unknown title", 140) or "Unknown title",
            "channel": clean_text(i.get("channel") or i.get("uploader") or "", 80), "duration": int(i.get("duration") or 0),
            "thumb": thumb, "url": url}


def _search_blocking(q):
    out = []
    try:
        if q.lower().startswith(("http://", "https://")):
            if not _safe_url(q):
                return []
            cmd = [sys.executable, "-m", "yt_dlp", "--dump-json", "--no-playlist", "--skip-download"] + _YTDLP_ARGS + _cookie_file_args() + ["--", q]
        else:
            cmd = [sys.executable, "-m", "yt_dlp", f"ytsearch14:{q}", "--dump-json", "--flat-playlist"] + _YTDLP_ARGS + _cookie_file_args()
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception as e:
        log("WEB", f"search failed for {q!r}: {type(e).__name__}: {e}")
        return []
    for line in r.stdout.splitlines():
        try:
            i = json.loads(line)
            if i.get("is_live") or i.get("live_status") in ("is_live", "is_upcoming"):
                continue
            it = _fmt_item(i)
            if it:
                if q.lower().startswith(("http://", "https://")) and "youtube" not in it["url"] and "youtu.be" not in it["url"]:
                    it["url"] = q
                out.append(it)
        except Exception:
            continue
    if not out:
        log("WEB", f"search returned nothing for {q!r}: rc={r.returncode} {(r.stderr or '')[-200:]}")
    # drop 10-second clips and 12-hour loops when there is enough left
    good = [x for x in out if not x["duration"] or 30 <= x["duration"] <= 3 * 3600]
    return (good if len(good) >= 3 else out)[:14]


async def search_songs(q):
    global _search_sem
    q = q.strip()[:200]
    hit = _search_cache.get(q.lower())
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    _search_sem = _search_sem or asyncio.Semaphore(2)
    async with _search_sem:
        res = await asyncio.to_thread(_search_blocking, q)
    if res:
        if len(_search_cache) > 200:
            _search_cache.clear()
        _search_cache[q.lower()] = (time.time(), res)
    return res


# ------------------------------------------------ the website API ----------------------------------------
_MUSIC_IDLE = {"status": "idle", "title": "", "channel": "", "thumb": "", "url": "", "pos": 0, "total": 0, "vol": 100,
               "repeat": False, "autoplay": True, "queue": [], "code": None, "error": ""}
_KEY_RE = re.compile(r"^SA9R-[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$")
_NOT_IN = "Connect the bot to your squad first"


def _music_state(slot):
    if slot is None or slot.bot is None:
        return dict(_MUSIC_IDLE)
    hub = slot.bot.hub
    out = dict(_MUSIC_IDLE, vol=hub.prefs["vol"], repeat=hub.prefs["repeat"], autoplay=hub.prefs["autoplay"], error=hub.error)
    if hub.busy:
        out.update(status="connecting", code=hub.code)
    elif hub.alive():
        sn = hub.snap
        state = sn.get("state") if sn.get("state") in ("playing", "paused", "loading", "ready") else "ready"
        pos, total = float(sn.get("pos") or 0), float(sn.get("total") or 0)
        if state == "playing":
            pos += max(0.0, min(time.time() - hub.snap_at, 3.0))       # smooth between two snapshots, never far ahead
        if total:
            pos = min(pos, total)
        out.update(status=state, code=hub.code, title=sn.get("title") or "", channel=sn.get("channel") or "", thumb=sn.get("thumb") or "",
                   url=sn.get("url") or "", pos=round(pos, 1), total=round(total, 1), vol=int(sn.get("vol") or hub.prefs["vol"]),
                   repeat=bool(sn.get("repeat")), autoplay=bool(sn.get("autoplay", True)), queue=list(sn.get("queue") or [])[:30],
                   error=hub.error or sn.get("error") or "")
    return out


def _bot_info(slot):
    if slot is None or slot.bot is None:
        return None
    return {"name": clean_text(slot.bot.s.get("name") or slot.name or "-", 40) or "-", "uid": str(slot.bot.s["uid"]), "online": slot.online()}


def _item_from_body(body):
    """-> (item dict | text | None, error).  The site sends the whole result card, a typed text is searched by the player."""
    it = body.get("item")
    if isinstance(it, dict):
        url = str(it.get("url") or "").strip()
        if not _safe_url(url):
            return None, "Only YouTube and SoundCloud links are supported"
        thumb = str(it.get("thumb") or "")
        try:
            dur = max(0, min(int(it.get("duration") or 0), 86400))
        except Exception:
            dur = 0
        return {"url": url[:300], "title": clean_text(it.get("title") or "Unknown title", 120), "channel": clean_text(it.get("channel") or "", 80),
                "thumb": thumb[:300] if thumb.startswith("https://") else "", "duration": dur}, ""
    song = clean_text(body.get("song") or "", 300)
    if song.lower().startswith(("http://", "https://")) and not _safe_url(song):
        return None, "Only YouTube and SoundCloud links are supported"
    return (song or None), ("" if song else "Choose a song first")


def _user_state(key, left, slot=None):
    slot = slot or POOL.slot_of(key)
    return {"ok": True, "remaining": int(left), "account": POOL.account_info(key), "bot": _bot_info(slot),
            "music": _music_state(slot), "notice": POOL.pop_notice(key)}


# ---- owner data
def _acc_rows():
    rows = []
    for aid, e in ACCOUNTS.data.items():
        s = POOL.slots.get(aid)
        st = "disabled" if not e.get("enabled", True) else (s.status if s else "starting")
        if s and s.online():
            st = "busy" if s.lease else "free"
        row = {"id": aid, "uid": e["uid"], "label": e.get("label", ""), "enabled": e.get("enabled", True), "ctl": bool(e.get("ctl")),
               "status": st, "name": s.name if s else "", "error": s.err if (s and st == "login_failed") else "",
               "key": None, "since": 0, "idle": 0, "song": "", "squad": "", "state": ""}
        if s and s.lease:
            hub = s.bot.hub if s.bot else None
            row.update(key=s.lease, since=int(time.time() - s.lease_since), idle=int(time.time() - s.last_act))
            if hub:
                row.update(song=hub.snap.get("title", "") if hub.alive() else "", squad=hub.code or "", state=hub.snap.get("state", "") if hub.alive() else "")
        rows.append(row)
    return rows


def _key_rows():
    rows = []
    for k, e in sorted(KEYS.data.items(), key=lambda kv: -kv[1]["created"]):
        rem = KEYS.remaining(k)
        s = POOL.slot_of(k)
        rows.append({"key": k, "seconds": e["seconds"], "created": e["created"], "note": e.get("note", ""),
                     "status": "unused" if rem is None else ("expired" if rem <= 0 else "active"),
                     "left": None if rem is None else max(0, int(rem)), "account": s.id if s else None,
                     "waiting": k in POOL.waiters})
    return rows


async def owner_api(path, body, tok, ip):
    if path == "/api/owner/login":
        if LIM.count(("ofail", ip), 900) >= 5 or LIM.count(("ofail", "all"), 900) >= 30:
            return 429, {"ok": False, "error": "Too many attempts. Try again in 15 minutes."}
        await asyncio.sleep(0.6)
        if not _same(body.get("password") or "", owner_password()):
            LIM.hit(("ofail", ip), 99, 900)
            LIM.hit(("ofail", "all"), 99, 900)
            log("WEB", f"owner login FAILED from {ip}")
            await asyncio.sleep(1.2)
            return 200, {"ok": False, "error": "Wrong password"}
        log("WEB", f"owner login from {ip}")
        return 200, {"ok": True, "token": SESS.create("owner", ip, True)}
    sess = SESS.get(tok, True)
    if not sess:
        return 401, {"ok": False, "error": "Please sign in again"}
    if not LIM.hit(("oapi", tok), 120, 60):
        return 429, {"ok": False, "error": "Slow down"}
    if path == "/api/owner/logout":
        SESS.drop(tok)
        return 200, {"ok": True}
    if path == "/api/owner/overview":
        accs = _acc_rows()
        return 200, {"ok": True, "accounts": accs, "keys": _key_rows(), "waiters": [{"key": k, "pos": i + 1} for i, k in enumerate(POOL.waiters)],
                     "sessions": sum(1 for v in SESS.t.values() if not v["owner"]), "idle_limit": IDLE_LIMIT, "version": VERSION,
                     "stats": {"total": len(accs), "free": sum(1 for a in accs if a["status"] == "free"), "busy": sum(1 for a in accs if a["status"] == "busy"),
                               "offline": sum(1 for a in accs if a["status"] in ("login", "login_failed", "starting", "offline")),
                               "disabled": sum(1 for a in accs if a["status"] == "disabled")}}
    if path == "/api/owner/account_add":
        aid, how = ACCOUNTS.add(body.get("uid"), body.get("pw"), body.get("label") or "", str(body.get("region") or "").upper()[:4])
        if not aid:
            return 200, {"ok": False, "error": how}
        POOL.sync()
        return 200, {"ok": True, "id": aid, "how": how}
    aid = str(body.get("id") or "")
    if path in ("/api/owner/account_remove", "/api/owner/account_toggle", "/api/owner/account_release"):
        if aid not in ACCOUNTS.data:
            return 200, {"ok": False, "error": "Account not found"}
        if path.endswith("remove"):
            ACCOUNTS.remove(aid)
            POOL.sync()
        elif path.endswith("toggle"):
            ACCOUNTS.data[aid]["enabled"] = not ACCOUNTS.data[aid].get("enabled", True)
            ACCOUNTS.save()
            POOL.sync()
        else:
            s = POOL.slots.get(aid)
            if s and s.lease:
                await POOL.release(s, "The owner released this account.")
        return 200, {"ok": True}
    if path == "/api/owner/key_create":
        sec = parse_duration(body.get("duration"))
        if not sec:
            return 200, {"ok": False, "error": "Duration like 30m, 12h, 1d, 7d, 2w"}
        n = max(1, min(int(body.get("count") or 1) if str(body.get("count") or 1).isdigit() else 1, 50))
        keys = [KEYS.create(sec, clean_text(body.get("note") or "owner panel", 40)) for _ in range(n)]
        return 200, {"ok": True, "keys": keys}
    if path == "/api/owner/key_delete":
        k = KEYS.norm(body.get("key"))
        s = POOL.slot_of(k)
        if s:
            await POOL.release(s, "Your key was removed.")
        POOL.leave_line(k)
        SESS.drop_key(k)
        return 200, {"ok": KEYS.delete(k)}
    return 404, {"ok": False, "error": "not found"}


async def api_handle(path, body, tok, ip):
    """-> (http status, dict)"""
    if path.startswith("/api/owner/"):
        return await owner_api(path, body, tok, ip)
    if path == "/api/public":
        if not LIM.hit(("pub", ip), 30, 60):
            return 429, {"ok": False}
        return 200, {"ok": True, "free": len(POOL.free_slots()), "capacity": POOL.capacity()}

    if path == "/api/login":
        recent = LIM.count(("fail", ip), 600)
        if recent >= 8 or LIM.count(("fail", "all"), 600) >= 120:
            return 429, {"ok": False, "error": "Too many attempts. Please wait ten minutes."}
        key = KEYS.norm(body.get("key"))
        k, left, err = (None, 0, "Invalid key")
        if _KEY_RE.match(key):
            k, left, err = KEYS.use(key)
        if not k:
            LIM.hit(("fail", ip), 99, 600)
            LIM.hit(("fail", "all"), 999, 600)
            await asyncio.sleep(1.0 + min(recent, 6) * 0.5)               # every failure is slower than the one before
            return 200, {"ok": False, "error": err}
        log("WEB", f"login {k[:9]}... from {ip}")
        POOL.seen[k] = time.time()
        tok = SESS.create(k, ip)
        return 200, dict(_user_state(k, left), token=tok)

    sess = SESS.get(tok)
    if not sess:
        return 401, {"ok": False, "error": "Please sign in again"}
    key = sess["key"]
    rem = KEYS.remaining(key)
    if key not in KEYS.data or rem is None or rem <= 0:
        SESS.drop_key(key)
        s = POOL.slot_of(key)
        if s:
            await POOL.release(s, "", notify=False)
        POOL.leave_line(key)
        return 401, {"ok": False, "error": "Your key has expired"}
    POOL.seen[key] = time.time()
    if not LIM.hit(("api", tok), 150, 60):
        return 429, {"ok": False, "error": "Too many requests, slow down a little"}

    if path == "/api/logout":
        SESS.drop(tok)
        return 200, {"ok": True}
    if path == "/api/state":
        return 200, _user_state(key, rem)
    if path == "/api/search":
        if not LIM.hit(("search", tok), 20, 60):
            return 200, {"ok": False, "error": "Searching too fast, wait a few seconds"}
        q = str(body.get("q") or "").strip()
        if len(q) < 2:
            return 200, {"ok": False, "error": "Type at least two characters"}
        POOL.touch(key)
        res = await search_songs(q)
        return 200, ({"ok": True, "results": res} if res else {"ok": False, "error": "No results found, try different words"})

    if path == "/api/connect":                          # borrow a free account, enter the squad and WAIT there (no song needed)
        code = str(body.get("code") or "").strip()
        if not code.isdigit() or not 4 <= len(code) <= 12:
            return 200, {"ok": False, "error": "The squad code is numbers only"}
        if not LIM.hit(("connect", tok), 8, 60):
            return 200, {"ok": False, "error": "Too many connection attempts, wait a minute"}
        status, obj = POOL.acquire(key)
        if status == "full":
            return 200, {"ok": False, "error": "The waiting line is full, please try again later"}
        if status == "waiting":
            return 200, dict(_user_state(key, rem), waiting=True)
        slot = obj
        POOL.touch(key)
        hub = slot.bot.hub
        if hub.busy:
            return 200, {"ok": False, "error": "The bot is joining a squad, please wait a few seconds"}
        if not (hub.alive() and hub.code == code):
            asyncio.create_task(slot.bot._guard(hub.come(code, None, origin="web")))        # a new squad stops the old one first
            hub.busy = True                              # visible at once ("joining"), come() clears it
            hub.code = code
        return 200, _user_state(key, rem, slot)

    if path == "/api/account":
        if body.get("action") == "cancel_wait":
            POOL.leave_line(key)
        return 200, _user_state(key, rem)

    slot = POOL.slot_of(key)
    if path in ("/api/play", "/api/queue"):
        if not LIM.hit(("act", tok), 40, 60):
            return 200, {"ok": False, "error": "Too many actions, slow down a little"}
        item, why = _item_from_body(body)
        if item is None:
            return 200, {"ok": False, "error": why}
        if slot is None or not slot.bot or not slot.bot.hub.alive():
            return 200, {"ok": False, "error": _NOT_IN}
        POOL.touch(key)
        verb = ("play" if path == "/api/play" else "queue") + ("j" if isinstance(item, dict) else "")
        await slot.bot.hub.command_wait(verb, json.dumps(item, ensure_ascii=True) if isinstance(item, dict) else item, origin="web", timeout=1.5)
        return 200, _user_state(key, rem, slot)

    if path == "/api/control":
        if not LIM.hit(("act", tok), 40, 60):
            return 200, {"ok": False, "error": "Too many actions, slow down a little"}
        a, v = str(body.get("action")), str(body.get("value") if body.get("value") is not None else "").strip()
        if slot is None:
            return 200, {"ok": False, "error": _NOT_IN}
        POOL.touch(key)
        if a == "leave":
            await POOL.release(slot, "", notify=False)               # the account goes straight back to the pool
            return 200, _user_state(key, rem)
        hub = slot.bot.hub if slot.bot else None
        if hub is None or not hub.alive():
            return 200, {"ok": False, "error": _NOT_IN}
        if a in ("pause", "resume", "skip", "clearq"):
            await hub.command_wait(a, origin="web")
        elif a == "vol" and v.isdigit():
            await hub.command_wait("vol", str(max(5, min(300, int(v)))), origin="web", timeout=1.0)
        elif a == "seek" and re.fullmatch(r"\d{1,5}(\.\d+)?", v):
            await hub.command_wait("seek", v, origin="web")
        elif a in ("repeat", "autoplay"):
            await hub.command_wait(a, "on" if v.lower() in ("1", "true", "on") else "off", origin="web", timeout=1.0)
        elif a == "dequeue" and v.isdigit():
            await hub.command_wait("dequeue", v, origin="web")
        else:
            return 200, {"ok": False, "error": "Unknown action"}
        return 200, _user_state(key, rem, slot)
    return 404, {"ok": False, "error": "not found"}


def _peer_is_local(ip):
    try:
        import ipaddress
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback
    except Exception:
        return False


_CONNS = {}
MAX_CONN_IP, MAX_CONN_ALL = 30, 400


def _headers(nonce="", https=False, html=False):
    csp = ("default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
           "img-src https: data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'" % nonce) if html else \
          "default-src 'none'; frame-ancestors 'none'"
    h = ("Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\nReferrer-Policy: no-referrer\r\n"
         "Cross-Origin-Opener-Policy: same-origin\r\nCross-Origin-Resource-Policy: same-origin\r\nX-Robots-Tag: noindex, nofollow\r\n"
         "Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()\r\nContent-Security-Policy: " + csp + "\r\n")
    if https:
        h += "Strict-Transport-Security: max-age=31536000\r\n"
    return h


async def _http_client(reader, writer):
    peer = (writer.get_extra_info("peername") or ("?",))[0]
    if len(_CONNS) > 2000:
        _CONNS.clear()
    if _CONNS.get(peer, 0) >= MAX_CONN_IP or sum(_CONNS.values()) >= MAX_CONN_ALL:
        writer.close()
        return
    _CONNS[peer] = _CONNS.get(peer, 0) + 1
    ip = peer
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        if len(head) > 16000:
            raise ValueError("headers too large")
        lines = head.decode("latin-1").split("\r\n")
        method, path, _ = lines[0].split(" ", 2)
        path = path.split("?", 1)[0]
        hd = {}
        for ln in lines[1:60]:
            if ":" in ln:
                a, _, b = ln.partition(":")
                hd[a.strip().lower()] = b.strip()
        # X-Forwarded-For is believed ONLY when the request comes from this phone / the local network (a tunnel),
        # otherwise anybody could fake it and skip every limit
        if _peer_is_local(peer) and hd.get("x-forwarded-for"):
            ip = hd["x-forwarded-for"].split(",")[0].strip()[:45] or peer
        https = hd.get("x-forwarded-proto", "") == "https"
        n = int(hd.get("content-length") or 0)
        if n < 0 or n > 20_000:
            raise ValueError("body too large")
        raw = await asyncio.wait_for(reader.readexactly(n), 10) if n else b""
        ctype, status, nonce = "application/json; charset=utf-8", 200, ""
        html = False
        if not LIM.hit(("ip", ip), 400, 60):
            status, payload = 429, b'{"ok":false,"error":"Too many requests"}'
        elif method == "GET" and path in ("/", "/index.html", "/owner", "/owner/"):
            nonce, html = _secrets.token_urlsafe(12), True
            page = OWNER_HTML if path.startswith("/owner") else SITE_HTML
            payload, ctype = page.replace("{{NONCE}}", nonce).encode("utf-8"), "text/html; charset=utf-8"
        elif method == "POST" and path.startswith("/api/"):
            origin = hd.get("origin", "")
            if origin and origin.split("://", 1)[-1].lower() != hd.get("host", "").lower():
                status, payload = 403, b'{"ok":false,"error":"forbidden"}'            # another website tries to use the API (CSRF)
            elif not hd.get("content-type", "").lower().startswith("application/json"):
                status, payload = 415, b'{"ok":false,"error":"json only"}'
            else:
                try:
                    body = json.loads(raw.decode("utf-8") or "{}")
                except Exception:
                    body = {}
                if not isinstance(body, dict):
                    body = {}
                status, obj = await api_handle(path, body, hd.get("x-token", "")[:80], ip)
                payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        elif path == "/favicon.ico":
            status, payload = 204, b""
        else:
            status, payload = 404, b'{"ok":false}'
        reason = {200: "OK", 204: "No Content", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 415: "Unsupported Media Type",
                  429: "Too Many Requests"}.get(status, "OK")
        writer.write((f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\nContent-Length: {len(payload)}\r\n"
                      f"{_headers(nonce, https, html)}Connection: close\r\n\r\n").encode() + payload)
        await writer.drain()
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, asyncio.LimitOverrunError, ValueError):
        pass
    except Exception as e:
        noisy("WEB", "http", f"request failed: {type(e).__name__}: {e}", first=5, every=100)
        try:
            writer.write(b'HTTP/1.1 500 Internal Server Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            await writer.drain()
        except Exception:
            pass
    finally:
        _CONNS[peer] = max(0, _CONNS.get(peer, 1) - 1)
        if not _CONNS[peer]:
            _CONNS.pop(peer, None)
        try:
            writer.close()
        except Exception:
            pass


def _local_ips():
    ips = []
    try:
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return ips


async def web_serve():
    if not web_port:
        return
    try:
        srv = await asyncio.start_server(_http_client, "0.0.0.0", int(web_port), limit=65536)
    except Exception as e:
        print(f"[WEB] could not open port {web_port}: {e}")
        return
    urls = [f"http://{ip}:{web_port}" for ip in _local_ips()] + [f"http://127.0.0.1:{web_port}"]
    print("[WEB] website:  " + "   ".join(urls))
    async with srv:
        await srv.serve_forever()


# ------------------------------------------------ Telegram bot (admin only) -----------------------------
def _tg_kb(rows):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


MENU_KB = _tg_kb([[("ساعة", "gen:1h"), ("يوم", "gen:1d")],
                  [("3 أيام", "gen:3d"), ("7 أيام", "gen:7d")],
                  [("30 يوم", "gen:30d"), ("المفاتيح", "keys")],
                  [("الحسابات", "accs"), ("اضافة حساب", "addacc")],
                  [("الحالة", "status"), ("رابط المالك", "ownerlink")]])
MENU_TXT = ("<b>SA9R MUSIC</b>\n\n<b>المفاتيح</b>\n<code>/gen 12h</code>  مفتاح 12 ساعة\n<code>/gen 7d 5</code>  خمسة مفاتيح اسبوع\n"
            "<code>/keys</code> القائمة    <code>/del KEY</code> حذف\n\n<b>الحسابات</b>\n"
            "<code>/addacc UID PASSWORD اسم</code>  اضافة حساب\n<code>/accs</code> القائمة\n<code>/delacc a2</code> حذف\n"
            "<code>/off a2</code> ايقاف    <code>/on a2</code> تشغيل    <code>/free a2</code> تحرير الحساب\n\n"
            "<b>المالك</b>\n<code>/ownerpass</code> كلمة سر لوحة المالك\n\nالمدة: m دقائق، h ساعات، d ايام، w اسابيع")
_tg_waiting_acc = {}


async def tg_api(method, **params):
    def call():
        r = requests.post(f"https://api.telegram.org/bot{tg_token}/{method}", json=params, timeout=40)
        return r.json()
    return await asyncio.to_thread(call)


async def tg_notify(text):
    """a message to the admin (accounts that fail, people waiting for an account...)"""
    if tg_token and tg_admin:
        try:
            await tg_api("sendMessage", chat_id=tg_admin, text=text)
        except Exception as e:
            noisy("TG", "notify", f"{type(e).__name__}: {e}", first=2, every=50)


POOL.alert = tg_notify


def _site_line():
    base = site_url.rstrip("/") if site_url else (f"http://{_local_ips()[0]}:{web_port}" if _local_ips() else "")
    return f"\n{base}" if base else ""


async def tg_gen(chat, dur, count=1):
    sec = parse_duration(dur)
    if not sec:
        return await tg_api("sendMessage", chat_id=chat, text="مدة غير صحيحة. أمثلة: 30m  12h  1d  7d  2w")
    keys = [KEYS.create(sec, "telegram") for _ in range(max(1, min(count, 20)))]
    txt = f"تم إنشاء {len(keys)} مفتاح ({fmt_span(sec)})\nيبدأ العد عند أول دخول:\n\n" + "\n".join(f"<code>{k}</code>" for k in keys) + _site_line()
    await tg_api("sendMessage", chat_id=chat, text=txt, parse_mode="HTML")


async def tg_keys(chat):
    items = sorted(KEYS.data.items(), key=lambda kv: -kv[1]["created"])[:40]
    if not items:
        return await tg_api("sendMessage", chat_id=chat, text="ما فيه مفاتيح بعد.")
    lines = []
    for k, e in items:
        s = KEYS.status(k)
        slot = POOL.slot_of(k)
        use = f"  (حساب {slot.id})" if slot else ("  (ينتظر)" if k in POOL.waiters else "")
        if s == "unused":
            lines.append(f"[جديد] <code>{k}</code>  {fmt_span(e['seconds'])}")
        elif s == "active":
            lines.append(f"[فعّال] <code>{k}</code>  باقي {fmt_span(KEYS.remaining(k))}{use}")
        else:
            lines.append(f"[منتهي] <code>{k}</code>")
    await tg_api("sendMessage", chat_id=chat, text="\n".join(lines) + "\n\nللحذف: /del KEY", parse_mode="HTML")


async def tg_accs(chat):
    rows = _acc_rows()
    if not rows:
        return await tg_api("sendMessage", chat_id=chat, parse_mode="HTML",
                            text="ما فيه حسابات. أضف حساب:\n<code>/addacc UID PASSWORD اسم</code>")
    names = {"free": "فاضي", "busy": "مشغول", "login": "يسجل دخول", "login_failed": "فشل الدخول", "disabled": "موقوف",
             "starting": "يبدأ", "offline": "غير متصل"}
    lines = []
    for r in rows:
        extra = f" - {r['song'][:25]}" if r["song"] else ""
        lines.append(f"<b>{r['id']}</b>  <code>{r['uid']}</code>  {r['label']}  [{names.get(r['status'], r['status'])}]{extra}")
    free = sum(1 for r in rows if r["status"] == "free")
    await tg_api("sendMessage", chat_id=chat, parse_mode="HTML",
                 text="\n".join(lines) + f"\n\nفاضي: {free} من {len(rows)}   |   ينتظرون: {len(POOL.waiters)}\n/delacc ID   /off ID   /on ID   /free ID")


async def tg_status(chat):
    rows = _acc_rows()
    active = sum(1 for k in KEYS.data if KEYS.status(k) == "active")
    txt = (f"<b>الحسابات:</b> {len(rows)}  (فاضي {sum(1 for r in rows if r['status'] == 'free')}، مشغول {sum(1 for r in rows if r['status'] == 'busy')}، "
           f"غير متصل {sum(1 for r in rows if r['status'] in ('login', 'login_failed', 'starting', 'offline'))})\n"
           f"<b>ينتظرون حساب:</b> {len(POOL.waiters)}\n<b>مفاتيح فعّالة:</b> {active}\n<b>جلسات مفتوحة:</b> {sum(1 for v in SESS.t.values() if not v['owner'])}")
    await tg_api("sendMessage", chat_id=chat, text=txt, parse_mode="HTML")


async def tg_addacc(chat, args, msg_id=None):
    """/addacc UID PASSWORD [label...]   (the message with the password is deleted afterwards)"""
    if len(args) < 2:
        return await tg_api("sendMessage", chat_id=chat, parse_mode="HTML", text="الصيغة:\n<code>/addacc UID PASSWORD اسم</code>")
    aid, how = ACCOUNTS.add(args[0], args[1], " ".join(args[2:]))
    if msg_id:
        try:
            await tg_api("deleteMessage", chat_id=chat, message_id=msg_id)         # the password must not stay in the chat
        except Exception:
            pass
    if not aid:
        return await tg_api("sendMessage", chat_id=chat, text=f"ما انضاف الحساب: {how}")
    POOL.sync()
    await tg_api("sendMessage", chat_id=chat, text=f"تم {'تحديث' if how == 'updated' else 'اضافة'} الحساب {aid} ({args[0]}). "
                                                   f"يسجل الدخول الحين، وبعدها يصير متاح للمستخدمين.\nمسحت رسالتك عشان الباسورد ما يبقى في الشات.")


async def tg_handle(upd):
    cb = upd.get("callback_query")
    msg = cb["message"] if cb else upd.get("message")
    if not msg:
        return
    frm = (cb or msg).get("from", {})
    chat = msg["chat"]["id"]
    text = (cb["data"] if cb else (msg.get("text") or "")).strip()
    if cb:
        await tg_api("answerCallbackQuery", callback_query_id=cb["id"])
    if text.startswith("/id") or not tg_admin:
        return await tg_api("sendMessage", chat_id=chat, parse_mode="HTML",
                            text=f"الأيدي حقك: <code>{frm.get('id')}</code>\nحطه في السطر <code>tg_admin = \"...\"</code> أعلى الملف وأعد التشغيل.")
    if str(frm.get("id")) != str(tg_admin):
        return                                                                  # strangers get no answer at all
    if not cb and chat in _tg_waiting_acc and not text.startswith("/"):        # "add account" button: the next message is "uid password"
        _tg_waiting_acc.pop(chat, None)
        return await tg_addacc(chat, text.split(), msg.get("message_id"))
    parts = text.replace("/", "", 1).replace(":", " ", 1).split() if text.startswith("/") or cb else []
    cmd, args = (parts[0].split("@")[0].lower() if parts else ""), parts[1:]
    if cmd in ("start", "menu", "help", ""):
        await tg_api("sendMessage", chat_id=chat, text=MENU_TXT, parse_mode="HTML", reply_markup=MENU_KB)
    elif cmd == "gen":
        await tg_gen(chat, args[0] if args else "1d", int(args[1]) if len(args) > 1 and args[1].isdigit() else 1)
    elif cmd == "keys":
        await tg_keys(chat)
    elif cmd in ("del", "delete"):
        k = KEYS.norm(args[0]) if args else ""
        s = POOL.slot_of(k)
        if s:
            await POOL.release(s, "Your key was removed.")
        POOL.leave_line(k)
        SESS.drop_key(k)
        await tg_api("sendMessage", chat_id=chat, text="تم الحذف" if (k and KEYS.delete(k)) else "المفتاح غير موجود")
    elif cmd == "status":
        await tg_status(chat)
    elif cmd == "accs":
        await tg_accs(chat)
    elif cmd == "addacc" and args:
        await tg_addacc(chat, args, None if cb else msg.get("message_id"))
    elif cmd == "addacc":
        _tg_waiting_acc[chat] = time.time()
        await tg_api("sendMessage", chat_id=chat, parse_mode="HTML", text="ارسل الحين:\n<code>UID PASSWORD اسم</code>\n(اختياري الاسم) - وبمسح رسالتك بعدها.")
    elif cmd in ("delacc", "off", "on", "free") and args:
        aid = args[0].lower()
        if aid not in ACCOUNTS.data:
            return await tg_api("sendMessage", chat_id=chat, text="الحساب غير موجود. شوف /accs")
        if cmd == "delacc":
            ACCOUNTS.remove(aid)
        elif cmd in ("off", "on"):
            ACCOUNTS.data[aid]["enabled"] = cmd == "on"
            ACCOUNTS.save()
        else:
            s = POOL.slots.get(aid)
            if s and s.lease:
                await POOL.release(s, "The owner released this account.")
        POOL.sync()
        await tg_api("sendMessage", chat_id=chat, text="تم")
    elif cmd == "ownerpass":
        base = site_url.rstrip("/") if site_url else (f"http://{_local_ips()[0]}:{web_port}" if _local_ips() else "")
        await tg_api("sendMessage", chat_id=chat, parse_mode="HTML",
                     text=f"لوحة المالك:\n{base}/owner\nكلمة السر: <code>{owner_password()}</code>")
    elif cmd == "ownerlink":
        base = site_url.rstrip("/") if site_url else (f"http://{_local_ips()[0]}:{web_port}" if _local_ips() else "")
        await tg_api("sendMessage", chat_id=chat, text=f"{base}/owner")
    else:
        await tg_api("sendMessage", chat_id=chat, text=MENU_TXT, parse_mode="HTML", reply_markup=MENU_KB)


async def tg_loop():
    if not tg_token:
        print("[TG] Telegram bot is off (set tg_token at the top of the file to turn it on)")
        return
    offset, shown, fails = 0, False, 0
    while True:
        try:
            r = await tg_api("getUpdates", offset=offset, timeout=25, allowed_updates=["message", "callback_query"])
            if not r.get("ok"):
                raise RuntimeError(str(r)[:150])
            fails = 0
            if not shown:
                shown = True
                print("[TG] Telegram bot is running" + ("" if tg_admin else "  - send it /id to learn your Telegram id"))
            for upd in r.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    await tg_handle(upd)
                except Exception as e:
                    log_err("TG", e, "update failed")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            fails += 1
            noisy("TG", "poll", f"{type(e).__name__}: {e}", first=3, every=50)
            await asyncio.sleep(min(6 * fails, 30))          # back off while the network is down


SITE_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#07070a">
<meta name="robots" content="noindex,nofollow">
<title>SA9R Music</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%2307070a'/%3E%3Cpath d='M9 22V10l14-2v12' fill='none' stroke='%23c9a96e' stroke-width='2'/%3E%3Ccircle cx='9' cy='22' r='3' fill='%23c9a96e'/%3E%3Ccircle cx='23' cy='20' r='3' fill='%23c9a96e'/%3E%3C/svg%3E">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;0,700;1,500&family=Manrope:wght@400;500;600;700&display=swap">
<style>
:root{--bg:#07070a;--bg2:#0d0d12;--panel:rgba(18,17,22,.74);--panel2:rgba(255,255,255,.035);--line:rgba(201,169,110,.15);--line2:rgba(201,169,110,.34);
--gold:#c9a96e;--gold2:#ecd9a8;--gold3:#8c7140;--txt:#f4f0e7;--mut:#948f82;--dim:#5b5850;--red:#df7d70;--grn:#8fc4a0;--amb:#e3b866;
--serif:"Cormorant Garamond","Playfair Display",Georgia,"Times New Roman",serif;--sans:"Manrope",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
html{scroll-behavior:smooth;color-scheme:dark}
body{background:var(--bg);color:var(--txt);font:15px/1.6 var(--sans);min-height:100vh;overflow-x:hidden;position:relative}
body::before{content:"";position:fixed;inset:-20%;z-index:-2;background:
 radial-gradient(40% 36% at 82% 8%,rgba(201,169,110,.17),transparent 70%),radial-gradient(34% 32% at 8% 90%,rgba(140,113,64,.15),transparent 70%),
 radial-gradient(30% 30% at 50% 50%,rgba(70,60,100,.10),transparent 70%);animation:drift 26s ease-in-out infinite alternate}
body::after{content:"";position:fixed;inset:0;z-index:-1;opacity:.05;pointer-events:none;
 background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E")}
@keyframes drift{from{transform:translate3d(-2%,-1%,0) scale(1)}to{transform:translate3d(2%,2%,0) scale(1.08)}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
button,input,select{font:inherit;color:inherit;border:0;background:none;outline:none}
button{cursor:pointer}
button:focus-visible,input:focus-visible,a:focus-visible{outline:2px solid var(--gold);outline-offset:2px}
svg{width:1em;height:1em;fill:currentColor;flex:none}
.hide{display:none!important}
.wrap{max-width:1200px;margin:0 auto;padding:0 28px}
.eyebrow{font-size:.68rem;letter-spacing:.3em;text-transform:uppercase;color:var(--gold);font-weight:600}
.brand{font-family:var(--serif);font-size:1.8rem;font-weight:600;letter-spacing:.09em;white-space:nowrap}
.brand b{color:var(--gold)}
.brand small{font:600 .58rem var(--sans);letter-spacing:.36em;color:var(--mut);margin-left:10px;vertical-align:middle}
.row{display:flex;align-items:center;gap:12px}
.btn{height:44px;padding:0 24px;border-radius:999px;font-weight:600;font-size:.82rem;letter-spacing:.07em;display:inline-flex;align-items:center;justify-content:center;gap:8px;transition:transform .2s,box-shadow .2s,background .2s,border-color .2s,opacity .2s;white-space:nowrap;position:relative;overflow:hidden}
.btn.gold{background:linear-gradient(135deg,#f0dfb4,#c9a96e 52%,#a2834b);color:#17120a;box-shadow:0 10px 30px -12px rgba(201,169,110,.65)}
.btn.gold::after{content:"";position:absolute;inset:0;background:linear-gradient(110deg,transparent 30%,rgba(255,255,255,.45) 50%,transparent 70%);transform:translateX(-120%);transition:transform .7s}
.btn.gold:hover::after{transform:translateX(120%)}
.btn.gold:hover{transform:translateY(-1px);box-shadow:0 14px 34px -12px rgba(201,169,110,.85)}
.btn.line{border:1px solid var(--line2);color:var(--gold2)}
.btn.line:hover{background:rgba(201,169,110,.1);border-color:var(--gold)}
.btn.red{border:1px solid rgba(223,125,112,.45);color:var(--red)}
.btn.red:hover{background:rgba(223,125,112,.1)}
.btn.sm{height:34px;padding:0 15px;font-size:.72rem}
.btn:disabled{opacity:.45;cursor:default;transform:none;box-shadow:none}
.btn:active:not(:disabled){transform:scale(.97)}
.ic{width:46px;height:46px;border-radius:50%;display:grid;place-items:center;font-size:1.2rem;color:var(--txt);transition:.2s;position:relative}
.ic:hover{background:rgba(255,255,255,.07)}
.ic:active{transform:scale(.92)}
.ic.on{color:var(--gold);background:rgba(201,169,110,.13)}
.ic.on::after{content:"";position:absolute;bottom:5px;width:4px;height:4px;border-radius:50%;background:var(--gold)}
.ic.play{width:68px;height:68px;font-size:1.6rem;background:linear-gradient(135deg,#f0dfb4,#c9a96e 55%,#a2834b);color:#17120a;box-shadow:0 14px 34px -12px rgba(201,169,110,.8)}
.ic.play:hover{transform:scale(1.06)}
.ic.play:active{transform:scale(.95)}
.field{width:100%;height:50px;padding:0 18px;border-radius:15px;border:1px solid var(--line);background:rgba(255,255,255,.035);transition:.2s;font-size:.95rem}
.field:focus{border-color:var(--gold);background:rgba(201,169,110,.06);box-shadow:0 0 0 4px rgba(201,169,110,.08)}
.field::placeholder{color:var(--dim)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:28px;padding:26px;backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);margin-bottom:22px;position:relative;box-shadow:inset 0 1px 0 rgba(255,255,255,.04),0 30px 60px -40px #000}
.panel h2{font:600 1.55rem var(--serif);display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:16px}
.pill{font:700 .6rem var(--sans);letter-spacing:.2em;text-transform:uppercase;padding:6px 12px;border-radius:999px;border:1px solid var(--line2);color:var(--gold2);white-space:nowrap}
.pill.live{color:#17120a;background:var(--gold);border-color:var(--gold)}
.pill.warn{color:var(--red);border-color:rgba(223,125,112,.45)}
.pill.ok{color:var(--grn);border-color:rgba(143,196,160,.45)}
.pill.amb{color:var(--amb);border-color:rgba(227,184,102,.45)}
.hint{color:var(--mut);font-size:.8rem;margin-top:12px}
.err{color:var(--red);font-size:.82rem;min-height:20px;margin-top:10px}
.vis{display:flex;gap:5px;align-items:flex-end;height:36px}
.vis i{width:4px;border-radius:2px;background:linear-gradient(var(--gold2),var(--gold));animation:eq 1.2s ease-in-out infinite}
.vis i:nth-child(2){animation-delay:.15s}.vis i:nth-child(3){animation-delay:.3s}.vis i:nth-child(4){animation-delay:.45s}.vis i:nth-child(5){animation-delay:.6s}
@keyframes eq{0%,100%{height:18%}50%{height:100%}}
.vis.off i{animation:none;height:16%;opacity:.35}
.toast{position:fixed;left:50%;bottom:calc(26px + env(safe-area-inset-bottom));transform:translateX(-50%);background:#17151c;border:1px solid var(--line2);color:var(--gold2);padding:13px 22px;border-radius:999px;font-size:.85rem;z-index:90;box-shadow:0 20px 50px -15px #000;max-width:92vw;text-align:center;animation:rise .25s ease-out}
@keyframes rise{from{opacity:0;transform:translate(-50%,10px)}to{opacity:1;transform:translate(-50%,0)}}
.modal{position:fixed;inset:0;background:rgba(4,4,6,.8);backdrop-filter:blur(12px);display:grid;place-items:center;z-index:70;padding:20px}
.sheet{width:100%;max-width:430px;background:linear-gradient(180deg,#15141a,#0d0d12);border:1px solid var(--line2);border-radius:28px;padding:34px 30px;box-shadow:0 50px 100px -30px #000;animation:rise2 .3s ease-out}
@keyframes rise2{from{opacity:0;transform:translateY(14px) scale(.98)}to{opacity:1;transform:none}}
.sheet h2{font-family:var(--serif);font-size:2.1rem;font-weight:600}
.sheet p{color:var(--mut);font-size:.9rem;margin:6px 0 22px}
@media(max-width:900px){.wrap{padding:0 18px}}

.top{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:calc(22px + env(safe-area-inset-top)) 0 22px}
.hero{padding:9vh 0 5vh;max-width:800px}
.hero h1{font-family:var(--serif);font-weight:500;font-size:clamp(2.8rem,7.4vw,5.4rem);line-height:1;margin:20px 0 24px;letter-spacing:-.015em}
.hero h1 em{font-style:italic;background:linear-gradient(90deg,#f6e7bf,#c9a96e);-webkit-background-clip:text;background-clip:text;color:transparent}
.hero p{color:var(--mut);font-size:1.07rem;max-width:580px;margin-bottom:34px}
.live-pill{display:inline-flex;align-items:center;gap:9px;margin-top:22px;font-size:.78rem;color:var(--mut);letter-spacing:.04em}
.live-pill i{width:8px;height:8px;border-radius:50%;background:var(--grn);box-shadow:0 0 0 0 rgba(143,196,160,.6);animation:pulse 2s infinite}
.live-pill.none i{background:var(--amb);animation:none}
@keyframes pulse{70%{box-shadow:0 0 0 9px rgba(143,196,160,0)}100%{box-shadow:0 0 0 0 rgba(143,196,160,0)}}
.rule{height:1px;background:linear-gradient(90deg,var(--line2),transparent);margin:6vh 0 5vh}
.feats{display:grid;grid-template-columns:repeat(3,1fr);gap:22px;padding-bottom:8vh}
.feat{border:1px solid var(--line);border-radius:24px;padding:30px 28px;background:var(--panel);backdrop-filter:blur(10px);transition:transform .3s,border-color .3s}
.feat:hover{transform:translateY(-4px);border-color:var(--line2)}
.feat i{font:italic 500 1.6rem var(--serif);color:var(--gold)}
.feat h3{font-family:var(--serif);font-size:1.5rem;font-weight:600;margin:10px 0 8px}
.feat p{color:var(--mut);font-size:.9rem}
.foot{border-top:1px solid var(--line);padding:26px 0 calc(26px + env(safe-area-inset-bottom));color:var(--dim);font-size:.68rem;letter-spacing:.32em;text-align:center}
.bar{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;padding:calc(16px + env(safe-area-inset-top)) 0 16px;border-bottom:1px solid var(--line)}
.timer{text-align:right}
.timer small{display:block;font-size:.58rem;letter-spacing:.24em;text-transform:uppercase;color:var(--mut)}
.timer span{font:600 1.05rem var(--serif);letter-spacing:.06em;color:var(--gold2);font-variant-numeric:tabular-nums}
.grid{display:grid;grid-template-columns:minmax(0,440px) minmax(0,1fr);gap:28px;padding:28px 0 90px;align-items:start}
.stat{color:var(--mut);font-size:.83rem;margin-top:12px;min-height:20px}
.stat b{color:var(--gold2);font-weight:600}
.sform{display:flex;gap:10px}
.acct{display:flex;align-items:center;gap:14px;margin-top:16px;padding:14px 16px;border-radius:18px;background:var(--panel2);border:1px solid var(--line)}
.acct .av{width:42px;height:42px;border-radius:50%;display:grid;place-items:center;background:linear-gradient(135deg,#2a2418,#14110b);border:1px solid var(--line2);font:600 1.15rem var(--serif);color:var(--gold2);flex:none}
.acct b{display:block;font-weight:600;font-size:.92rem;line-height:1.25}
.acct small{color:var(--mut);font-size:.72rem}
.acct .grow{flex:1;min-width:0}
.acct .grow b,.acct .grow small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ring{position:relative;width:46px;height:46px;flex:none}
.ring svg{width:46px;height:46px;transform:rotate(-90deg)}
.ring circle{fill:none;stroke-width:3}
.ring .bg{stroke:rgba(255,255,255,.1)}.ring .fg{stroke:var(--amb);stroke-linecap:round;transition:stroke-dashoffset 1s linear}
.ring span{position:absolute;inset:0;display:grid;place-items:center;font-size:.62rem;font-weight:700;font-variant-numeric:tabular-nums;color:var(--amb)}
.wait{text-align:center;padding:10px 6px 4px}
.wait .big{font:600 3.6rem/1 var(--serif);color:var(--gold2);margin:8px 0}
.wait p{color:var(--mut);font-size:.88rem;margin-bottom:14px}
.wait .vis{justify-content:center;margin:0 auto 6px}
.banner{border:1px solid rgba(227,184,102,.4);background:rgba(227,184,102,.07);color:var(--amb);border-radius:18px;padding:14px 16px;font-size:.86rem;margin-bottom:18px;display:flex;gap:12px;align-items:flex-start;justify-content:space-between}
.banner button{color:var(--amb);opacity:.8;font-size:1.1rem;line-height:1}
.art{position:relative;aspect-ratio:16/10;border-radius:22px;overflow:hidden;background:linear-gradient(135deg,#1a1820,#0b0a0f);border:1px solid var(--line);display:grid;place-items:center}
.art img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.art::after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,transparent 40%,rgba(7,7,10,.82))}
.art .vis{position:absolute;left:18px;bottom:16px;z-index:1;height:26px}
.glow{position:absolute;inset:-30px;z-index:-1;filter:blur(50px) saturate(1.4);opacity:.45;background-size:cover;background-position:center;transition:opacity .6s;pointer-events:none}
.ttl{font:600 1.6rem/1.2 var(--serif);margin:20px 0 2px;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.sub{color:var(--mut);font-size:.86rem;min-height:22px}
.prog{height:24px;display:flex;align-items:center;cursor:pointer;margin-top:12px;touch-action:none}
.prog div{position:relative;width:100%;height:4px;border-radius:2px;background:rgba(255,255,255,.1);transition:height .15s}
.prog:hover div{height:6px}
.prog i{position:absolute;left:0;top:0;bottom:0;border-radius:2px;background:linear-gradient(90deg,var(--gold3),var(--gold),var(--gold2));width:0}
.prog i::after{content:"";position:absolute;right:-7px;top:50%;width:14px;height:14px;margin-top:-7px;border-radius:50%;background:var(--gold2);box-shadow:0 0 0 5px rgba(201,169,110,.2)}
.times{display:flex;justify-content:space-between;color:var(--mut);font-size:.75rem;font-variant-numeric:tabular-nums}
.ctl{display:flex;align-items:center;justify-content:center;gap:12px;margin:12px 0 6px}
.tog{display:flex;gap:10px;margin-top:6px;flex-wrap:wrap;justify-content:center}
.vol{display:flex;align-items:center;gap:12px;color:var(--mut);margin-top:14px}
.vol output{width:44px;text-align:right;font-size:.78rem;font-variant-numeric:tabular-nums}
input[type=range]{-webkit-appearance:none;appearance:none;flex:1;height:4px;border-radius:2px;background:rgba(255,255,255,.12);cursor:pointer}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:18px;height:18px;border-radius:50%;background:var(--gold2);box-shadow:0 0 0 5px rgba(201,169,110,.2)}
input[type=range]::-moz-range-thumb{width:18px;height:18px;border:0;border-radius:50%;background:var(--gold2)}
.q{display:flex;flex-direction:column;gap:6px}
.item{display:flex;gap:14px;align-items:center;padding:10px;border-radius:18px;border:1px solid transparent;transition:.2s}
.item:hover{background:var(--panel2);border-color:var(--line)}
.th{position:relative;width:132px;aspect-ratio:16/9;border-radius:13px;overflow:hidden;background:#17151b;flex:none}
.th img{width:100%;height:100%;object-fit:cover;display:block;transition:transform .4s}
.item:hover .th img{transform:scale(1.06)}
.th span{position:absolute;right:6px;bottom:6px;background:rgba(7,7,10,.85);padding:1px 7px;border-radius:6px;font-size:.68rem;font-variant-numeric:tabular-nums}
.meta{min-width:0;flex:1}
.meta b{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-weight:600;font-size:.93rem;line-height:1.35}
.meta small{display:block;color:var(--mut);font-size:.78rem;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.acts{display:flex;gap:8px;margin-top:10px}
.item.qi .th{width:86px}
.num{width:22px;text-align:center;font:500 1.15rem var(--serif);color:var(--gold);flex:none}
.empty{border:1px dashed var(--line2);border-radius:20px;padding:36px 18px;text-align:center;color:var(--mut);font-size:.88rem}
.empty b{display:block;font:600 1.3rem var(--serif);color:var(--gold2);margin-bottom:4px}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 4px}
.chip{padding:6px 14px;border-radius:999px;border:1px solid var(--line);color:var(--mut);font-size:.76rem;transition:.2s}
.chip:hover{border-color:var(--gold);color:var(--gold2)}
.skel{height:84px;border-radius:18px;background:linear-gradient(100deg,rgba(255,255,255,.03) 30%,rgba(255,255,255,.075) 50%,rgba(255,255,255,.03) 70%);background-size:200% 100%;animation:sk 1.2s linear infinite;margin-bottom:6px}
@keyframes sk{to{background-position:-200% 0}}
.mini{position:fixed;left:12px;right:12px;bottom:calc(12px + env(safe-area-inset-bottom));z-index:40;background:rgba(18,17,22,.94);backdrop-filter:blur(16px);border:1px solid var(--line2);border-radius:20px;padding:8px 10px;display:none;align-items:center;gap:12px;box-shadow:0 20px 50px -15px #000}
.mini img{width:46px;height:46px;border-radius:12px;object-fit:cover;background:#17151b}
.mini .meta b{font-size:.84rem;-webkit-line-clamp:1}
.mini .ic{width:42px;height:42px}
@media(max-width:900px){.grid{grid-template-columns:1fr}.feats{grid-template-columns:1fr}.mini.show{display:flex}}
@media(max-width:520px){.th{width:104px}.panel{padding:20px;border-radius:24px}.timer{text-align:left}.sform .btn{padding:0 18px}}
</style>
</head>
<body>

<div id="landing">
 <div class="wrap">
  <div class="top">
   <div class="brand">SA9R<b>.</b><small>MUSIC</small></div>
   <button class="btn line sm" id="openLogin1" type="button">Member access</button>
  </div>
  <section class="hero">
   <div class="vis"><i></i><i></i><i></i><i></i><i></i></div>
   <div class="eyebrow" style="margin-top:14px">Private music concierge</div>
   <h1>Your squad deserves a <em>finer soundtrack.</em></h1>
   <p>A dedicated music bot joins your squad's voice room the moment you ask. Choose any song from an elegant console and enjoy crisp, uninterrupted playback.</p>
   <button class="btn gold" id="openLogin2" type="button" style="height:56px;padding:0 42px">Enter with your key</button>
   <div class="live-pill" id="livepill"><i></i><span id="livetxt">Checking availability</span></div>
  </section>
  <div class="rule"></div>
  <section class="feats">
   <div class="feat"><i>I</i><h3>Instant arrival</h3><p>Enter your squad code once. A free bot account is assigned to you and joins quietly, waiting for your first choice.</p></div>
   <div class="feat"><i>II</i><h3>Curated search</h3><p>Browse results with artwork and duration, then play or queue with a single touch.</p></div>
   <div class="feat"><i>III</i><h3>Complete control</h3><p>Pause, skip, seek, repeat, autoplay and volume, all from one refined screen.</p></div>
  </section>
 </div>
 <div class="foot">SA9R MUSIC</div>
</div>

<div class="modal hide" id="modal">
 <form class="sheet" id="loginForm" autocomplete="off">
  <div class="eyebrow">Members only</div>
  <h2 style="margin-top:8px">Welcome back</h2>
  <p>Enter the access key you received.</p>
  <input class="field" id="keyin" placeholder="SA9R-XXXX-XXXX-XXXX" autocomplete="off" autocapitalize="characters" spellcheck="false" maxlength="40">
  <div class="err" id="loginerr" role="alert"></div>
  <div class="row" style="margin-top:14px">
   <button class="btn gold" id="loginbtn" style="flex:1" type="submit">Enter</button>
   <button class="btn line" id="loginCancel" type="button">Cancel</button>
  </div>
 </form>
</div>

<div id="app" class="hide">
 <div class="wrap">
  <div class="bar">
   <div class="brand" style="font-size:1.5rem">SA9R<b>.</b></div>
   <div class="row" style="gap:18px">
    <span class="pill" id="avail">-</span>
    <div class="timer"><small>Access remaining</small><span id="left">--:--:--</span></div>
    <button class="btn line sm" id="logoutBtn" type="button">Sign out</button>
   </div>
  </div>

  <div class="grid">
   <div>
    <div id="banner" class="banner hide"><span id="bannertxt"></span><button type="button" id="bannerx" aria-label="Dismiss">&times;</button></div>

    <div class="panel" id="squadPanel">
     <h2>Squad <span class="pill" id="conn">Not connected</span></h2>

     <div id="waitBox" class="wait hide">
      <div class="vis"><i></i><i></i><i></i><i></i><i></i></div>
      <div class="eyebrow">All accounts are busy</div>
      <div class="big" id="waitpos">1</div>
      <p id="waittxt">Your position in line. You will be notified the moment an account is free.</p>
      <div class="row" style="justify-content:center">
       <button class="btn line sm" id="notifyBtn" type="button">Enable notifications</button>
       <button class="btn red sm" id="cancelWait" type="button">Leave the line</button>
      </div>
     </div>

     <div id="connBox">
      <form class="sform" id="connForm">
       <input class="field" id="code" inputmode="numeric" placeholder="Squad code" autocomplete="off" maxlength="12">
       <button class="btn gold" id="cbtn" type="submit">Connect</button>
      </form>
      <div class="stat" id="cstat">Enter your squad code. A free bot joins and waits for your song.</div>
     </div>

     <div class="acct hide" id="acct">
      <div class="av" id="av">B</div>
      <div class="grow"><b id="botname">-</b><small id="botuid"></small></div>
      <div class="ring hide" id="ring" title="The account is released when idle"><svg viewBox="0 0 46 46"><circle class="bg" cx="23" cy="23" r="20"/><circle class="fg" id="ringfg" cx="23" cy="23" r="20" stroke-dasharray="125.7" stroke-dashoffset="0"/></svg><span id="ringtxt">3:00</span></div>
      <button class="btn line sm" id="leaveBtn" type="button">Release</button>
     </div>
     <div class="hint hide" id="idlehint">Play a song to keep the account. It returns to the pool after 3 minutes without music.</div>
    </div>

    <div class="panel" id="playerPanel">
     <div class="glow" id="glow"></div>
     <h2>Now playing <span class="pill" id="status">Idle</span></h2>
     <div class="art"><img id="cover" class="hide" alt=""><div class="vis off" id="vis"><i></i><i></i><i></i><i></i><i></i></div></div>
     <div class="ttl" id="title">Nothing playing</div>
     <div class="sub" id="sub">Connect your squad, then pick a song.</div>
     <div class="prog" id="prog"><div><i id="fill"></i></div></div>
     <div class="times"><span id="pos">0:00</span><span id="tot">0:00</span></div>
     <div class="ctl">
      <button class="ic" id="rep" type="button" aria-label="Repeat" title="Repeat"><svg viewBox="0 0 24 24"><path d="M7 7h10v3l4-4-4-4v3H5v6h2zm10 10H7v-3l-4 4 4 4v-3h12v-6h-2z"/></svg></button>
      <button class="ic play" id="pp" type="button" aria-label="Play or pause"><svg viewBox="0 0 24 24" id="ppi"><path d="M8 5v14l11-7z"/></svg></button>
      <button class="ic" id="skip" type="button" aria-label="Next" title="Next"><svg viewBox="0 0 24 24"><path d="M6 6l9 6-9 6zM17 6h2v12h-2z"/></svg></button>
     </div>
     <div class="tog"><button class="btn line sm" id="auto" type="button">Autoplay related songs</button></div>
     <div class="vol"><svg viewBox="0 0 24 24"><path d="M3 10v4h4l5 4V6L7 10z"/></svg><input type="range" id="vol" min="5" max="200" value="100" aria-label="Volume"><output id="volo">100%</output></div>
    </div>

    <div class="panel hide" id="qpanel">
     <h2>Up next <button class="btn line sm" id="clearq" type="button">Clear</button></h2>
     <div class="q" id="queue"></div>
    </div>
   </div>

   <div>
    <div class="panel">
     <h2>Discover</h2>
     <form class="sform" id="searchForm">
      <input class="field" id="q" placeholder="Song, artist, or a YouTube link" autocomplete="off" maxlength="200">
      <button class="btn gold" type="submit" id="sbtn">Search</button>
     </form>
     <div class="chips" id="chips"></div>
     <div class="q" id="res"></div>
     <div class="empty" id="emptyres"><b>Find your next song</b>Results appear here with artwork and duration.</div>
    </div>
   </div>
  </div>
 </div>
</div>

<div class="mini" id="mini">
 <img id="miniimg" alt=""><div class="meta"><b id="minit">Nothing playing</b><small id="minis"></small></div>
 <button class="ic" id="minipp" type="button" aria-label="Play or pause"><svg viewBox="0 0 24 24" id="minippi"><path d="M8 5v14l11-7z"/></svg></button>
</div>
<div class="toast hide" id="toast" role="status"></div>

<script nonce="{{NONCE}}">
(function(){
'use strict';
const $=id=>document.getElementById(id);
const on=(id,ev,fn)=>$(id).addEventListener(ev,fn);
let TOKEN=null,leftAt=0,st=null,pollT=null,polling=false,seeking=false,lastPos=0;
const LIVE=['playing','paused','loading','ready'];
const LBL={idle:'Not connected',connecting:'Joining',loading:'Preparing',playing:'Live',paused:'Paused',ready:'Standing by'};
const store={get(k){try{return localStorage.getItem(k)}catch(e){return null}},set(k,v){try{localStorage.setItem(k,v)}catch(e){}},del(k){try{localStorage.removeItem(k)}catch(e){}}};

function toast(m,ms){const t=$('toast');t.textContent=m;t.classList.remove('hide');clearTimeout(toast.h);toast.h=setTimeout(()=>t.classList.add('hide'),ms||3400)}
function mmss(s){s=Math.max(0,Math.round(s||0));return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')}
function hms(s){s=Math.max(0,Math.floor(s));const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60),x=s%60,p=n=>String(n).padStart(2,'0');return(d?d+'d ':'')+p(h)+':'+p(m)+':'+p(x)}
function el(tag,cls,txt){const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e}
function svg(d){const s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.setAttribute('viewBox','0 0 24 24');const p=document.createElementNS('http://www.w3.org/2000/svg','path');p.setAttribute('d',d);s.appendChild(p);return s}
const D_PLAY='M8 5v14l11-7z',D_PAUSE='M7 5h4v14H7zM13 5h4v14h-4z';

async function api(path,body){
  const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Token':TOKEN||''},body:JSON.stringify(body||{})});
  let j={};try{j=await r.json()}catch(e){}
  if(r.status===401){logout(j.error||'Your session has ended');throw new Error('auth')}
  if(r.status===429&&!j.error)j.error='Too many requests, please slow down';
  return j;
}

/* ---------- sound + notifications ---------- */
let actx=null;
function unlockAudio(){try{if(!actx)actx=new (window.AudioContext||window.webkitAudioContext)();if(actx.state==='suspended')actx.resume()}catch(e){}}
document.addEventListener('click',unlockAudio,{passive:true});
function chime(){try{unlockAudio();if(!actx)return;const t=actx.currentTime;[659.25,880,1318.5].forEach((f,i)=>{const o=actx.createOscillator(),g=actx.createGain();o.type='sine';o.frequency.value=f;g.gain.setValueAtTime(0,t+i*.14);g.gain.linearRampToValueAtTime(.16,t+i*.14+.03);g.gain.exponentialRampToValueAtTime(.0001,t+i*.14+.7);o.connect(g);g.connect(actx.destination);o.start(t+i*.14);o.stop(t+i*.14+.75)})}catch(e){}}
function notify(title,body){try{if('Notification' in window&&Notification.permission==='granted'&&document.hidden)new Notification(title,{body:body})}catch(e){}}

/* ---------- login ---------- */
function openLogin(){$('modal').classList.remove('hide');$('loginerr').textContent='';setTimeout(()=>$('keyin').focus(),60)}
function closeLogin(){$('modal').classList.add('hide')}
on('openLogin1','click',openLogin);on('openLogin2','click',openLogin);on('loginCancel','click',closeLogin);
$('modal').addEventListener('click',e=>{if(e.target===$('modal'))closeLogin()});
$('loginForm').addEventListener('submit',async e=>{
  e.preventDefault();const k=$('keyin').value.trim();if(!k)return;
  $('loginbtn').disabled=true;$('loginerr').textContent='';
  try{
    const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:k})});
    const j=await r.json();
    if(!j.ok)$('loginerr').textContent=j.error||'Invalid key';
    else{TOKEN=j.token;store.set('sa9r_token',TOKEN);$('keyin').value='';closeLogin();enter(j)}
  }catch(x){$('loginerr').textContent='Unable to reach the server'}
  $('loginbtn').disabled=false;
});
function enter(j){
  $('landing').classList.add('hide');$('app').classList.remove('hide');
  applyAll(j);clearInterval(pollT);pollT=setInterval(poll,1500);
  renderChips();
}
function logout(msg){
  const t=TOKEN;clearInterval(pollT);TOKEN=null;store.del('sa9r_token');
  if(t)fetch('/api/logout',{method:'POST',headers:{'Content-Type':'application/json','X-Token':t},body:'{}'}).catch(()=>{});
  $('app').classList.add('hide');$('landing').classList.remove('hide');document.title='SA9R Music';
  if(msg&&typeof msg==='string')toast(msg,4800);loadPublic();
}
on('logoutBtn','click',()=>logout());

/* ---------- live clock ---------- */
setInterval(()=>{
  if(!TOKEN)return;const s=(leftAt-Date.now())/1000;$('left').textContent=hms(s);
  if(s<=0)logout('Your access key has expired');
  if(st&&st.music&&st.music.status==='playing'&&st.music.total>0&&!seeking)paint(Math.min(st.music.total,st.music.pos+(Date.now()-st.at)/1000));
  if(st&&st.account&&st.account.idle_left!=null){const l=Math.max(0,st.account.idle_left-(Date.now()-st.at)/1000);ring(l)}
},250);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&TOKEN)poll()});

async function poll(){
  if(polling||!TOKEN)return;polling=true;
  try{const j=await api('/api/state');if(j.ok)applyAll(j)}catch(e){}
  polling=false;
}
function esc(s){return String(s)}

/* ---------- render ---------- */
function ring(left){
  const total=180,frac=Math.max(0,Math.min(1,left/total));
  $('ringfg').style.strokeDashoffset=String(125.7*(1-frac));$('ringtxt').textContent=mmss(left);
}
function applyAll(j){
  st=Object.assign({},j,{at:Date.now()});
  leftAt=Date.now()+j.remaining*1000;
  const a=j.account||{},m=j.music||{status:'idle'},bot=j.bot;
  // availability
  const av=$('avail');
  if(a.status==='leased'){av.textContent='Account assigned';av.className='pill live'}
  else if(a.status==='waiting'){av.textContent='In line #'+a.position;av.className='pill amb'}
  else if(a.free>0){av.textContent=a.free+' account'+(a.free>1?'s':'')+' available';av.className='pill ok'}
  else{av.textContent='All accounts busy';av.className='pill amb'}
  // squad / waiting boxes
  const waiting=a.status==='waiting',leased=a.status==='leased';
  $('waitBox').classList.toggle('hide',!waiting);$('connBox').classList.toggle('hide',waiting);
  if(waiting){$('waitpos').textContent=String(a.position);$('waittxt').textContent=a.position===1?'You are next. You will be notified the moment an account is free.':(a.position-1)+' people ahead of you. You will be notified the moment an account is free.'}
  $('acct').classList.toggle('hide',!(leased&&bot));
  if(leased&&bot){$('botname').textContent=bot.name;$('botuid').textContent='UID '+bot.uid;$('av').textContent=(bot.name||'B').charAt(0).toUpperCase()}
  const showRing=leased&&a.idle_left!=null;$('ring').classList.toggle('hide',!showRing);$('idlehint').classList.toggle('hide',!showRing);
  if(showRing)ring(a.idle_left);
  applyMusic(m,leased);
  if(j.notice)handleNotice(j.notice);
}
function applyMusic(m,leased){
  const live=LIVE.includes(m.status),active=m.status==='playing'||m.status==='paused'||m.status==='loading';
  const pill=$('status');pill.textContent=LBL[m.status]||m.status;pill.className='pill'+(m.status==='playing'?' live':'');
  const c=$('conn');c.textContent=live?'Connected':(m.status==='connecting'?'Joining':'Not connected');c.className='pill'+(live?' live':'');
  $('cbtn').textContent=live?'Move':'Connect';
  const cs=$('cstat');cs.textContent='';
  if(m.error&&!live){const s=el('span',null,m.error);s.style.color='var(--red)';cs.appendChild(s)}
  else if(m.status==='connecting'){cs.append('Joining squad ');cs.appendChild(el('b',null,m.code||''));cs.append('...')}
  else if(live){cs.append('Connected to squad ');cs.appendChild(el('b',null,m.code||''));cs.append('. Pick any song on the right.')}
  else cs.textContent='Enter your squad code. A free bot joins and waits for your song.';
  $('title').textContent=m.title||(m.status==='loading'?'Preparing your song...':'Nothing playing');
  $('sub').textContent=active?(m.channel||''):(live?'Search for a song and press Play.':'Connect your squad, then pick a song.');
  if(m.error&&live&&!active)$('sub').textContent=m.error;
  const cv=$('cover'),gl=$('glow');
  if(m.thumb&&active){if(cv.dataset.s!==m.thumb){cv.src=m.thumb;cv.dataset.s=m.thumb;gl.style.backgroundImage='url("'+m.thumb.replace(/"/g,'')+'")'}cv.classList.remove('hide');gl.style.opacity='.5'}
  else{cv.classList.add('hide');cv.dataset.s='';gl.style.opacity='0'}
  $('vis').classList.toggle('off',m.status!=='playing');
  $('tot').textContent=mmss(m.total);if(!seeking)paint(m.pos);
  const playing=m.status==='playing'||m.status==='loading';
  [$('ppi'),$('minippi')].forEach(i=>i.firstChild.setAttribute('d',playing?D_PAUSE:D_PLAY));
  $('rep').classList.toggle('on',!!m.repeat);
  $('auto').classList.toggle('gold',!!m.autoplay);$('auto').classList.toggle('line',!m.autoplay);
  if(document.activeElement!==$('vol')){const v=Math.min(200,m.vol||100);$('vol').value=v;$('volo').value=v+'%'}
  if(m.code&&!$('code').value&&document.activeElement!==$('code'))$('code').value=m.code;
  drawQueue(m.queue||[]);
  // mini player + tab title
  const mini=$('mini');mini.classList.toggle('show',active);
  $('minit').textContent=m.title||'';$('minis').textContent=m.channel||'';
  if(m.thumb)$('miniimg').src=m.thumb;
  document.title=(m.status==='playing'&&m.title)?m.title+' - SA9R Music':'SA9R Music';
}
function paint(p){const t=st&&st.music?st.music.total:0;lastPos=p;$('pos').textContent=mmss(p);$('fill').style.width=(t>0?Math.min(100,p/t*100):0)+'%'}
let qsig='';
function drawQueue(q){
  const sig=JSON.stringify(q.map(x=>x.url));if(sig===qsig)return;qsig=sig;
  $('qpanel').classList.toggle('hide',!q.length);const box=$('queue');box.textContent='';
  q.forEach((it,i)=>{
    const d=el('div','item qi');d.appendChild(el('div','num',String(i+1)));
    const th=el('div','th');if(it.thumb){const im=new Image();im.src=it.thumb;im.alt='';im.loading='lazy';th.appendChild(im)}d.appendChild(th);
    const m=el('div','meta');m.appendChild(el('b',null,it.title));m.appendChild(el('small',null,(it.channel||'')+(it.duration?'  -  '+mmss(it.duration):'')));d.appendChild(m);
    const x=el('button','ic');x.type='button';x.title='Remove';x.appendChild(svg('M18.3 5.7 12 12l6.3 6.3-1.4 1.4L10.6 13.4 4.3 19.7 2.9 18.3 9.2 12 2.9 5.7 4.3 4.3l6.3 6.3 6.3-6.3z'));
    x.addEventListener('click',()=>ctl('dequeue',i+1));d.appendChild(x);box.appendChild(d);
  });
}
function handleNotice(n){
  if(n.type==='ready'){chime();toast(n.text,6000);notify('SA9R Music',n.text);
    const code=$('code').value.trim();if(/^\d{4,12}$/.test(code))setTimeout(()=>connect(true),600)}
  else{showBanner(n.text);toast(n.text,6000)}
}
function showBanner(t){$('bannertxt').textContent=t;$('banner').classList.remove('hide')}
on('bannerx','click',()=>$('banner').classList.add('hide'));

/* ---------- actions ---------- */
async function act(path,body,okmsg){
  try{const j=await api(path,body);if(!j.ok)toast(j.error||'Something went wrong');else{if(okmsg)toast(okmsg);if(j.music)applyAll(j)}return j}catch(e){return{ok:false}}
}
function ctl(a,v){return act('/api/control',{action:a,value:v==null?'':String(v)})}
const isLive=()=>st&&st.account&&st.account.status==='leased'&&st.music&&LIVE.includes(st.music.status);
function togglePause(){
  if(!isLive()){toast('Connect the bot to your squad first');return}
  const s=st.music.status;if(s==='paused')ctl('resume');else if(s==='playing')ctl('pause');else if(s==='ready')toast('Choose a song to play')
}
function toggle(k){if(!isLive()){toast('Connect the bot to your squad first');return}ctl(k,st.music[k]?'off':'on')}
on('pp','click',togglePause);on('minipp','click',togglePause);on('skip','click',()=>{if(!isLive())toast('Connect the bot to your squad first');else ctl('skip')});
on('rep','click',()=>toggle('repeat'));on('auto','click',()=>toggle('autoplay'));on('clearq','click',()=>ctl('clearq'));
on('leaveBtn','click',async()=>{const j=await act('/api/control',{action:'leave'});if(j.ok)toast('Account released')});
on('cancelWait','click',()=>act('/api/account',{action:'cancel_wait'},'You left the line'));
on('notifyBtn','click',async()=>{
  try{if(!('Notification' in window)){toast('Notifications are not supported here');return}
    const p=await Notification.requestPermission();toast(p==='granted'?'Notifications enabled':'You will still hear a chime on this page')}catch(e){}
});
const volEl=$('vol');volEl.addEventListener('input',()=>{$('volo').value=volEl.value+'%'});volEl.addEventListener('change',()=>ctl('vol',volEl.value));

async function connect(auto){
  const code=$('code').value.trim();
  if(!/^\d{4,12}$/.test(code)){if(!auto)toast('Enter the numeric squad code');$('code').focus();return false}
  $('cbtn').disabled=true;const j=await act('/api/connect',{code});
  $('cbtn').disabled=false;
  if(j.ok&&j.account){
    if(j.account.status==='waiting'){toast('All accounts are busy. You are in line #'+j.account.position,5000);try{if('Notification' in window&&Notification.permission==='default')Notification.requestPermission()}catch(e){}}
    else if(!auto)toast('Joining your squad...');
  }
  return !!(j.ok&&j.account&&j.account.status==='leased');
}
$('connForm').addEventListener('submit',e=>{e.preventDefault();connect(false)});
async function ensureConnected(){
  if(isLive())return true;
  const a=st&&st.account;
  if(a&&a.status==='waiting'){toast('You are in line #'+a.position+'. We will notify you.');return false}
  if(st&&st.music&&st.music.status==='connecting'){toast('The bot is still joining, one moment');return false}
  const code=$('code').value.trim();
  if(!/^\d{4,12}$/.test(code)){toast('Enter your squad code and connect first');$('code').focus();window.scrollTo({top:0,behavior:'smooth'});return false}
  if(!await connect(false))return false;
  for(let i=0;i<70;i++){await new Promise(r=>setTimeout(r,1000));await poll();if(isLive())return true;if(st&&st.music&&st.music.status!=='connecting')break}
  toast(st&&st.music&&st.music.error?st.music.error:'Could not join the squad');return false;
}
async function pick(r,now){
  if(!await ensureConnected())return;
  const item={url:r.url,title:r.title,channel:r.channel,thumb:r.thumb,duration:r.duration};
  await act(now?'/api/play':'/api/queue',{item},now?'Playing: '+r.title.slice(0,40):'Added to the queue');
}

/* ---------- seek ---------- */
(function(){
  const p=$('prog');let down=false;
  const at=e=>{const r=p.getBoundingClientRect();return Math.max(0,Math.min(1,(e.clientX-r.left)/r.width))};
  const ok=()=>st&&st.music&&st.music.total&&['playing','paused'].includes(st.music.status);
  p.addEventListener('pointerdown',e=>{if(!ok())return;down=seeking=true;try{p.setPointerCapture(e.pointerId)}catch(x){}paint(at(e)*st.music.total)});
  p.addEventListener('pointermove',e=>{if(down)paint(at(e)*st.music.total)});
  p.addEventListener('pointerup',e=>{if(!down)return;down=false;const s=at(e)*st.music.total;ctl('seek',Math.round(s)).then(()=>{seeking=false})});
  p.addEventListener('pointercancel',()=>{down=seeking=false});
})();
document.addEventListener('keydown',e=>{
  if(!TOKEN||e.target.tagName==='INPUT'||e.ctrlKey||e.metaKey||e.altKey)return;
  if(e.code==='Space'){e.preventDefault();togglePause()}
  else if(e.key==='n'||e.key==='N'){if(isLive())ctl('skip')}
  else if(e.key==='ArrowRight'&&isLive()&&st.music.total)ctl('seek',Math.min(st.music.total-2,Math.round(lastPos+10)));
  else if(e.key==='ArrowLeft'&&isLive()&&st.music.total)ctl('seek',Math.max(0,Math.round(lastPos-10)));
});

/* ---------- search ---------- */
function recents(){try{return JSON.parse(store.get('sa9r_recent')||'[]').slice(0,6)}catch(e){return[]}}
function renderChips(){
  const box=$('chips');box.textContent='';
  recents().forEach(t=>{const b=el('button','chip',t);b.type='button';b.addEventListener('click',()=>{$('q').value=t;$('searchForm').requestSubmit()});box.appendChild(b)});
}
$('searchForm').addEventListener('submit',async e=>{
  e.preventDefault();const q=$('q').value.trim();if(!q)return;
  $('sbtn').disabled=true;$('emptyres').classList.add('hide');const box=$('res');box.textContent='';
  for(let i=0;i<4;i++)box.appendChild(el('div','skel'));
  try{
    const j=await api('/api/search',{q});box.textContent='';
    if(!j.ok||!j.results||!j.results.length){const em=$('emptyres');em.textContent='';em.appendChild(el('b',null,'Nothing found'));em.append(j.error||'Try different words');em.classList.remove('hide')}
    else{
      j.results.forEach(r=>box.appendChild(card(r)));
      const list=[q].concat(recents().filter(x=>x.toLowerCase()!==q.toLowerCase())).slice(0,6);store.set('sa9r_recent',JSON.stringify(list));renderChips();
    }
  }catch(x){box.textContent=''}
  $('sbtn').disabled=false;
});
function card(r){
  const d=el('div','item');
  const th=el('div','th');if(r.thumb){const im=new Image();im.loading='lazy';im.alt='';im.src=r.thumb;th.appendChild(im)}
  if(r.duration)th.appendChild(el('span',null,mmss(r.duration)));d.appendChild(th);
  const m=el('div','meta');m.appendChild(el('b',null,r.title));m.appendChild(el('small',null,r.channel||''));
  const a=el('div','acts');
  const p=el('button','btn gold sm','Play');p.type='button';p.addEventListener('click',()=>pick(r,true));
  const q=el('button','btn line sm','Queue');q.type='button';q.addEventListener('click',()=>pick(r,false));
  a.append(p,q);m.appendChild(a);d.appendChild(m);return d;
}

/* ---------- landing availability + boot ---------- */
async function loadPublic(){
  try{const r=await fetch('/api/public',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});const j=await r.json();
    const pill=$('livepill');if(j.ok){const f=j.free;pill.classList.toggle('none',f===0);$('livetxt').textContent=j.capacity===0?'Bots are starting up':(f>0?f+' bot'+(f>1?'s':'')+' ready right now':'All bots are in use, join the line')}}
  catch(e){}
}
loadPublic();setInterval(()=>{if(!TOKEN)loadPublic()},20000);
(async()=>{
  const t=store.get('sa9r_token');if(!t)return;TOKEN=t;
  try{const j=await api('/api/state');if(j.ok)enter(j);else logout()}catch(e){}
})();
})();
</script>
</body>
</html>
'''

OWNER_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#07070a">
<meta name="robots" content="noindex,nofollow">
<title>SA9R Music - Owner</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%2307070a'/%3E%3Cpath d='M9 22V10l14-2v12' fill='none' stroke='%23c9a96e' stroke-width='2'/%3E%3Ccircle cx='9' cy='22' r='3' fill='%23c9a96e'/%3E%3Ccircle cx='23' cy='20' r='3' fill='%23c9a96e'/%3E%3C/svg%3E">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@500;600;700&family=Manrope:wght@400;500;600;700&display=swap">
<style>
:root{--bg:#07070a;--bg2:#0d0d12;--panel:rgba(18,17,22,.74);--panel2:rgba(255,255,255,.035);--line:rgba(201,169,110,.15);--line2:rgba(201,169,110,.34);
--gold:#c9a96e;--gold2:#ecd9a8;--gold3:#8c7140;--txt:#f4f0e7;--mut:#948f82;--dim:#5b5850;--red:#df7d70;--grn:#8fc4a0;--amb:#e3b866;
--serif:"Cormorant Garamond","Playfair Display",Georgia,"Times New Roman",serif;--sans:"Manrope",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
html{scroll-behavior:smooth;color-scheme:dark}
body{background:var(--bg);color:var(--txt);font:15px/1.6 var(--sans);min-height:100vh;overflow-x:hidden;position:relative}
body::before{content:"";position:fixed;inset:-20%;z-index:-2;background:
 radial-gradient(40% 36% at 82% 8%,rgba(201,169,110,.17),transparent 70%),radial-gradient(34% 32% at 8% 90%,rgba(140,113,64,.15),transparent 70%),
 radial-gradient(30% 30% at 50% 50%,rgba(70,60,100,.10),transparent 70%);animation:drift 26s ease-in-out infinite alternate}
body::after{content:"";position:fixed;inset:0;z-index:-1;opacity:.05;pointer-events:none;
 background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E")}
@keyframes drift{from{transform:translate3d(-2%,-1%,0) scale(1)}to{transform:translate3d(2%,2%,0) scale(1.08)}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
button,input,select{font:inherit;color:inherit;border:0;background:none;outline:none}
button{cursor:pointer}
button:focus-visible,input:focus-visible,a:focus-visible{outline:2px solid var(--gold);outline-offset:2px}
svg{width:1em;height:1em;fill:currentColor;flex:none}
.hide{display:none!important}
.wrap{max-width:1200px;margin:0 auto;padding:0 28px}
.eyebrow{font-size:.68rem;letter-spacing:.3em;text-transform:uppercase;color:var(--gold);font-weight:600}
.brand{font-family:var(--serif);font-size:1.8rem;font-weight:600;letter-spacing:.09em;white-space:nowrap}
.brand b{color:var(--gold)}
.brand small{font:600 .58rem var(--sans);letter-spacing:.36em;color:var(--mut);margin-left:10px;vertical-align:middle}
.row{display:flex;align-items:center;gap:12px}
.btn{height:44px;padding:0 24px;border-radius:999px;font-weight:600;font-size:.82rem;letter-spacing:.07em;display:inline-flex;align-items:center;justify-content:center;gap:8px;transition:transform .2s,box-shadow .2s,background .2s,border-color .2s,opacity .2s;white-space:nowrap;position:relative;overflow:hidden}
.btn.gold{background:linear-gradient(135deg,#f0dfb4,#c9a96e 52%,#a2834b);color:#17120a;box-shadow:0 10px 30px -12px rgba(201,169,110,.65)}
.btn.gold::after{content:"";position:absolute;inset:0;background:linear-gradient(110deg,transparent 30%,rgba(255,255,255,.45) 50%,transparent 70%);transform:translateX(-120%);transition:transform .7s}
.btn.gold:hover::after{transform:translateX(120%)}
.btn.gold:hover{transform:translateY(-1px);box-shadow:0 14px 34px -12px rgba(201,169,110,.85)}
.btn.line{border:1px solid var(--line2);color:var(--gold2)}
.btn.line:hover{background:rgba(201,169,110,.1);border-color:var(--gold)}
.btn.red{border:1px solid rgba(223,125,112,.45);color:var(--red)}
.btn.red:hover{background:rgba(223,125,112,.1)}
.btn.sm{height:34px;padding:0 15px;font-size:.72rem}
.btn:disabled{opacity:.45;cursor:default;transform:none;box-shadow:none}
.btn:active:not(:disabled){transform:scale(.97)}
.ic{width:46px;height:46px;border-radius:50%;display:grid;place-items:center;font-size:1.2rem;color:var(--txt);transition:.2s;position:relative}
.ic:hover{background:rgba(255,255,255,.07)}
.ic:active{transform:scale(.92)}
.ic.on{color:var(--gold);background:rgba(201,169,110,.13)}
.ic.on::after{content:"";position:absolute;bottom:5px;width:4px;height:4px;border-radius:50%;background:var(--gold)}
.ic.play{width:68px;height:68px;font-size:1.6rem;background:linear-gradient(135deg,#f0dfb4,#c9a96e 55%,#a2834b);color:#17120a;box-shadow:0 14px 34px -12px rgba(201,169,110,.8)}
.ic.play:hover{transform:scale(1.06)}
.ic.play:active{transform:scale(.95)}
.field{width:100%;height:50px;padding:0 18px;border-radius:15px;border:1px solid var(--line);background:rgba(255,255,255,.035);transition:.2s;font-size:.95rem}
.field:focus{border-color:var(--gold);background:rgba(201,169,110,.06);box-shadow:0 0 0 4px rgba(201,169,110,.08)}
.field::placeholder{color:var(--dim)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:28px;padding:26px;backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);margin-bottom:22px;position:relative;box-shadow:inset 0 1px 0 rgba(255,255,255,.04),0 30px 60px -40px #000}
.panel h2{font:600 1.55rem var(--serif);display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:16px}
.pill{font:700 .6rem var(--sans);letter-spacing:.2em;text-transform:uppercase;padding:6px 12px;border-radius:999px;border:1px solid var(--line2);color:var(--gold2);white-space:nowrap}
.pill.live{color:#17120a;background:var(--gold);border-color:var(--gold)}
.pill.warn{color:var(--red);border-color:rgba(223,125,112,.45)}
.pill.ok{color:var(--grn);border-color:rgba(143,196,160,.45)}
.pill.amb{color:var(--amb);border-color:rgba(227,184,102,.45)}
.hint{color:var(--mut);font-size:.8rem;margin-top:12px}
.err{color:var(--red);font-size:.82rem;min-height:20px;margin-top:10px}
.vis{display:flex;gap:5px;align-items:flex-end;height:36px}
.vis i{width:4px;border-radius:2px;background:linear-gradient(var(--gold2),var(--gold));animation:eq 1.2s ease-in-out infinite}
.vis i:nth-child(2){animation-delay:.15s}.vis i:nth-child(3){animation-delay:.3s}.vis i:nth-child(4){animation-delay:.45s}.vis i:nth-child(5){animation-delay:.6s}
@keyframes eq{0%,100%{height:18%}50%{height:100%}}
.vis.off i{animation:none;height:16%;opacity:.35}
.toast{position:fixed;left:50%;bottom:calc(26px + env(safe-area-inset-bottom));transform:translateX(-50%);background:#17151c;border:1px solid var(--line2);color:var(--gold2);padding:13px 22px;border-radius:999px;font-size:.85rem;z-index:90;box-shadow:0 20px 50px -15px #000;max-width:92vw;text-align:center;animation:rise .25s ease-out}
@keyframes rise{from{opacity:0;transform:translate(-50%,10px)}to{opacity:1;transform:translate(-50%,0)}}
.modal{position:fixed;inset:0;background:rgba(4,4,6,.8);backdrop-filter:blur(12px);display:grid;place-items:center;z-index:70;padding:20px}
.sheet{width:100%;max-width:430px;background:linear-gradient(180deg,#15141a,#0d0d12);border:1px solid var(--line2);border-radius:28px;padding:34px 30px;box-shadow:0 50px 100px -30px #000;animation:rise2 .3s ease-out}
@keyframes rise2{from{opacity:0;transform:translateY(14px) scale(.98)}to{opacity:1;transform:none}}
.sheet h2{font-family:var(--serif);font-size:2.1rem;font-weight:600}
.sheet p{color:var(--mut);font-size:.9rem;margin:6px 0 22px}
@media(max-width:900px){.wrap{padding:0 18px}}

.top{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;padding:calc(18px + env(safe-area-inset-top)) 0 18px;border-bottom:1px solid var(--line)}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:22px 0}
.tab{padding:10px 20px;border-radius:999px;border:1px solid var(--line);color:var(--mut);font-weight:600;font-size:.8rem;letter-spacing:.06em;transition:.2s}
.tab:hover{color:var(--gold2);border-color:var(--line2)}
.tab.on{background:linear-gradient(135deg,#f0dfb4,#c9a96e);color:#17120a;border-color:transparent}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:14px;margin-bottom:22px}
.stat{border:1px solid var(--line);border-radius:22px;padding:20px 22px;background:var(--panel)}
.stat small{display:block;font-size:.62rem;letter-spacing:.24em;text-transform:uppercase;color:var(--mut)}
.stat b{display:block;font:600 2.5rem/1.1 var(--serif);color:var(--gold2);margin-top:6px}
.stat.g b{color:var(--grn)}.stat.a b{color:var(--amb)}
.tbl{width:100%;border-collapse:collapse;font-size:.85rem}
.tbl th{font:700 .6rem var(--sans);letter-spacing:.22em;text-transform:uppercase;color:var(--mut);text-align:left;padding:10px 12px;border-bottom:1px solid var(--line)}
.tbl td{padding:13px 12px;border-bottom:1px solid rgba(255,255,255,.05);vertical-align:middle}
.tbl tr:hover td{background:rgba(255,255,255,.02)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.8rem;letter-spacing:.03em}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch}
.form{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-bottom:16px}
.form .field{height:46px}
.acts{display:flex;gap:6px;flex-wrap:wrap}
.muted{color:var(--mut)}
.empty{border:1px dashed var(--line2);border-radius:20px;padding:30px 18px;text-align:center;color:var(--mut);font-size:.88rem}
.keybox{border:1px solid var(--line2);background:rgba(201,169,110,.06);border-radius:18px;padding:16px 18px;margin-bottom:16px}
.keybox .mono{display:block;color:var(--gold2);font-size:.95rem;padding:3px 0}
.live-card{border:1px solid var(--line);border-radius:20px;padding:16px 18px;background:var(--panel2);margin-bottom:10px;display:flex;justify-content:space-between;gap:14px;flex-wrap:wrap;align-items:center}
.live-card b{display:block;font-weight:600}
.live-card small{color:var(--mut)}
@media(max-width:700px){.tbl th:nth-child(n+5),.tbl td:nth-child(n+5){display:none}.wrap{padding:0 14px}}
</style>
</head>
<body>

<div class="modal" id="loginModal">
 <form class="sheet" id="loginForm" autocomplete="off">
  <div class="eyebrow">Restricted area</div>
  <h2 style="margin-top:8px">Owner console</h2>
  <p>Enter the owner password.</p>
  <input class="field" id="pw" type="password" placeholder="Password" autocomplete="current-password" maxlength="100">
  <div class="err" id="loginerr" role="alert"></div>
  <button class="btn gold" id="loginbtn" type="submit" style="width:100%;margin-top:12px">Sign in</button>
 </form>
</div>

<div class="modal hide" id="confirmModal">
 <div class="sheet">
  <h2 id="cfTitle">Are you sure?</h2>
  <p id="cfText"></p>
  <div class="row"><button class="btn red" id="cfYes" type="button" style="flex:1">Confirm</button><button class="btn line" id="cfNo" type="button">Cancel</button></div>
 </div>
</div>

<div id="app" class="hide">
 <div class="wrap">
  <div class="top">
   <div class="brand">SA9R<b>.</b><small>OWNER</small></div>
   <div class="row"><span class="pill ok" id="ver">live</span><button class="btn line sm" id="logout" type="button">Sign out</button></div>
  </div>
  <div class="tabs" id="tabs">
   <button class="tab on" type="button" data-t="overview">Overview</button>
   <button class="tab" type="button" data-t="accounts">Accounts</button>
   <button class="tab" type="button" data-t="keys">Keys</button>
   <button class="tab" type="button" data-t="live">Live sessions</button>
  </div>

  <section id="t-overview">
   <div class="stats" id="stats"></div>
   <div class="panel"><h2>Right now</h2><div id="nowList"></div></div>
  </section>

  <section id="t-accounts" class="hide">
   <div class="panel">
    <h2>Add an account</h2>
    <form class="form" id="accForm">
     <input class="field" id="a_uid" placeholder="Game UID" inputmode="numeric" maxlength="16" autocomplete="off">
     <input class="field" id="a_pw" type="password" placeholder="Password" maxlength="200" autocomplete="new-password">
     <input class="field" id="a_label" placeholder="Label (optional)" maxlength="30" autocomplete="off">
     <input class="field" id="a_region" placeholder="Region (default)" maxlength="4" autocomplete="off">
     <button class="btn gold" type="submit">Add account</button>
    </form>
    <div class="err" id="accerr"></div>
    <div class="hint">Each account is logged in automatically and lent to one key at a time. It returns to the pool after 3 minutes without music.</div>
   </div>
   <div class="panel"><h2>Accounts</h2><div class="scroll"><table class="tbl"><thead><tr><th>ID</th><th>UID</th><th>Name</th><th>Status</th><th>Used by</th><th>Song</th><th></th></tr></thead><tbody id="accBody"></tbody></table></div><div class="empty hide" id="accEmpty">No accounts yet. Add one above or with /addacc in Telegram.</div></div>
  </section>

  <section id="t-keys" class="hide">
   <div class="panel">
    <h2>Create keys</h2>
    <form class="form" id="keyForm">
     <input class="field" id="k_dur" placeholder="Duration: 12h, 1d, 7d, 2w" value="1d" maxlength="8" autocomplete="off">
     <input class="field" id="k_count" placeholder="How many" value="1" inputmode="numeric" maxlength="2" autocomplete="off">
     <input class="field" id="k_note" placeholder="Note (customer name)" maxlength="40" autocomplete="off">
     <button class="btn gold" type="submit">Generate</button>
    </form>
    <div class="err" id="keyerr"></div>
    <div class="keybox hide" id="newKeys"></div>
   </div>
   <div class="panel"><h2>Keys</h2><div class="scroll"><table class="tbl"><thead><tr><th>Key</th><th>Status</th><th>Time</th><th>Note</th><th>Account</th><th></th></tr></thead><tbody id="keyBody"></tbody></table></div><div class="empty hide" id="keyEmpty">No keys yet.</div></div>
  </section>

  <section id="t-live" class="hide">
   <div class="panel"><h2>Active sessions</h2><div id="liveList"></div></div>
   <div class="panel"><h2>Waiting line</h2><div id="waitList"></div></div>
  </section>
 </div>
</div>
<div class="toast hide" id="toast" role="status"></div>

<script nonce="{{NONCE}}">
(function(){
'use strict';
const $=id=>document.getElementById(id);
let TOKEN=null,timer=null,data=null,busy=false,cfAction=null;
const store={get(k){try{return sessionStorage.getItem(k)}catch(e){return null}},set(k,v){try{sessionStorage.setItem(k,v)}catch(e){}},del(k){try{sessionStorage.removeItem(k)}catch(e){}}};
function toast(m,ms){const t=$('toast');t.textContent=m;t.classList.remove('hide');clearTimeout(toast.h);toast.h=setTimeout(()=>t.classList.add('hide'),ms||3000)}
function el(tag,cls,txt){const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e}
function span(txt,cls){return el('span',cls||'pill',txt)}
function dur(s){s=Math.max(0,Math.floor(s));const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);return d?d+'d '+h+'h':(h?h+'h '+m+'m':m+'m '+(s%60)+'s')}
async function api(path,body){
  const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Token':TOKEN||''},body:JSON.stringify(body||{})});
  let j={};try{j=await r.json()}catch(e){}
  if(r.status===401&&TOKEN){signout('Session ended, please sign in again');throw new Error('auth')}
  return j;
}
function signout(msg){clearInterval(timer);TOKEN=null;store.del('sa9r_owner');$('app').classList.add('hide');$('loginModal').classList.remove('hide');$('pw').value='';if(msg)$('loginerr').textContent=msg}
$('logout').addEventListener('click',()=>{if(TOKEN)fetch('/api/owner/logout',{method:'POST',headers:{'Content-Type':'application/json','X-Token':TOKEN},body:'{}'}).catch(()=>{});signout()});
$('loginForm').addEventListener('submit',async e=>{
  e.preventDefault();$('loginbtn').disabled=true;$('loginerr').textContent='';
  try{const j=await api('/api/owner/login',{password:$('pw').value});
    if(j.ok){TOKEN=j.token;store.set('sa9r_owner',TOKEN);start()}else $('loginerr').textContent=j.error||'Wrong password'}
  catch(x){$('loginerr').textContent='Unable to reach the server'}
  $('loginbtn').disabled=false;
});
function start(){$('loginModal').classList.add('hide');$('app').classList.remove('hide');refresh();clearInterval(timer);timer=setInterval(refresh,3000)}
async function refresh(){
  if(busy||!TOKEN)return;busy=true;
  try{const j=await api('/api/owner/overview');if(j.ok){data=j;render()}}catch(e){}
  busy=false;
}
/* tabs */
$('tabs').addEventListener('click',e=>{const b=e.target.closest('.tab');if(!b)return;
  document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('on',t===b));
  ['overview','accounts','keys','live'].forEach(n=>$('t-'+n).classList.toggle('hide',n!==b.dataset.t))});
/* confirm modal */
function confirmThen(title,text,fn){$('cfTitle').textContent=title;$('cfText').textContent=text;cfAction=fn;$('confirmModal').classList.remove('hide')}
$('cfNo').addEventListener('click',()=>{cfAction=null;$('confirmModal').classList.add('hide')});
$('cfYes').addEventListener('click',async()=>{const f=cfAction;cfAction=null;$('confirmModal').classList.add('hide');if(f)await f()});
async function call(path,body,ok){try{const j=await api(path,body);if(!j.ok)toast(j.error||'Failed');else{if(ok)toast(ok);refresh()}return j}catch(e){return{ok:false}}}

const ST={free:['Free','pill ok'],busy:['In use','pill live'],login:['Logging in','pill amb'],login_failed:['Login failed','pill warn'],disabled:['Disabled','pill'],starting:['Starting','pill amb'],offline:['Offline','pill warn']};
function btn(txt,cls,fn){const b=el('button','btn sm '+cls,txt);b.type='button';b.addEventListener('click',fn);return b}
function td(child){const c=document.createElement('td');if(child!=null){if(typeof child==='string')c.textContent=child;else c.appendChild(child)}return c}
function render(){
  const s=data.stats;$('ver').textContent=data.version;
  const st=$('stats');st.textContent='';
  [['Accounts',s.total,''],['Free',s.free,'g'],['In use',s.busy,'a'],['Offline',s.offline,''],['Waiting',data.waiters.length,'a'],['Browsers',data.sessions,'']].forEach(x=>{
    const d=el('div','stat '+x[2]);d.appendChild(el('small',null,x[0]));d.appendChild(el('b',null,String(x[1])));st.appendChild(d)});
  // overview list
  const nl=$('nowList');nl.textContent='';
  const busyA=data.accounts.filter(a=>a.status==='busy');
  if(!busyA.length)nl.appendChild(el('div','empty','Nobody is using an account right now.'));
  busyA.forEach(a=>nl.appendChild(liveCard(a)));
  // accounts
  const tb=$('accBody');tb.textContent='';$('accEmpty').classList.toggle('hide',data.accounts.length>0);
  data.accounts.forEach(a=>{
    const tr=document.createElement('tr');const m=ST[a.status]||[a.status,'pill'];
    tr.appendChild(td(a.id));
    const u=td(a.uid);u.className='mono';tr.appendChild(u);
    tr.appendChild(td(a.name||a.label||'-'));
    tr.appendChild(td(span(m[0],m[1])));
    tr.appendChild(td(a.key?a.key.slice(0,9)+'...':'-'));
    tr.appendChild(td(a.song||(a.error?a.error.slice(0,40):'-')));
    const act=document.createElement('td');const w=el('div','acts');
    if(a.key)w.appendChild(btn('Release','line',()=>confirmThen('Release this account?','The person using it is disconnected.',()=>call('/api/owner/account_release',{id:a.id},'Released'))));
    w.appendChild(btn(a.enabled?'Disable':'Enable','line',()=>call('/api/owner/account_toggle',{id:a.id})));
    w.appendChild(btn('Delete','red',()=>confirmThen('Delete account '+a.id+'?','It is logged out and removed from the pool.',()=>call('/api/owner/account_remove',{id:a.id},'Deleted'))));
    act.appendChild(w);tr.appendChild(act);tb.appendChild(tr);
  });
  // keys
  const kb=$('keyBody');kb.textContent='';$('keyEmpty').classList.toggle('hide',data.keys.length>0);
  data.keys.slice(0,200).forEach(k=>{
    const tr=document.createElement('tr');
    const kc=td(k.key);kc.className='mono';tr.appendChild(kc);
    tr.appendChild(td(span(k.status==='unused'?'New':k.status==='active'?'Active':'Expired',k.status==='active'?'pill live':(k.status==='expired'?'pill warn':'pill'))));
    tr.appendChild(td(k.status==='unused'?dur(k.seconds):(k.left!=null?dur(k.left)+' left':'-')));
    tr.appendChild(td(k.note||'-'));
    tr.appendChild(td(k.account||(k.waiting?'waiting':'-')));
    const act=document.createElement('td');const w=el('div','acts');
    w.appendChild(btn('Copy','line',()=>copy(k.key)));
    w.appendChild(btn('Delete','red',()=>confirmThen('Delete this key?',k.key+' stops working immediately.',()=>call('/api/owner/key_delete',{key:k.key},'Key deleted'))));
    act.appendChild(w);tr.appendChild(act);kb.appendChild(tr);
  });
  // live
  const ll=$('liveList');ll.textContent='';
  if(!busyA.length)ll.appendChild(el('div','empty','No active sessions.'));
  busyA.forEach(a=>ll.appendChild(liveCard(a,true)));
  const wl=$('waitList');wl.textContent='';
  if(!data.waiters.length)wl.appendChild(el('div','empty','Nobody is waiting.'));
  data.waiters.forEach(w=>{const c=el('div','live-card');const d=el('div');d.appendChild(el('b',null,'#'+w.pos+'  '+w.key));d.appendChild(el('small',null,'waiting for a free account'));c.appendChild(d);wl.appendChild(c)});
}
function liveCard(a,withBtn){
  const c=el('div','live-card');const d=el('div');
  d.appendChild(el('b',null,(a.name||a.label||a.uid)+'  ('+a.id+')'));
  d.appendChild(el('small',null,'Key '+a.key+'  |  squad '+(a.squad||'-')+'  |  '+(a.song?a.song.slice(0,40):'no song')+'  |  '+dur(a.since)+' in use  |  idle '+dur(a.idle)));
  c.appendChild(d);
  if(withBtn)c.appendChild(btn('Release','line',()=>confirmThen('Release this account?','The person using it is disconnected.',()=>call('/api/owner/account_release',{id:a.id},'Released'))));
  return c;
}
function copy(t){
  if(navigator.clipboard&&window.isSecureContext)navigator.clipboard.writeText(t).then(()=>toast('Copied'),()=>toast('Copy failed'));
  else{const i=document.createElement('textarea');i.value=t;document.body.appendChild(i);i.select();try{document.execCommand('copy');toast('Copied')}catch(e){toast('Copy failed')}i.remove()}
}
$('accForm').addEventListener('submit',async e=>{
  e.preventDefault();$('accerr').textContent='';
  const j=await call('/api/owner/account_add',{uid:$('a_uid').value,pw:$('a_pw').value,label:$('a_label').value,region:$('a_region').value},'Account saved, logging in...');
  if(j.ok){$('a_uid').value=$('a_pw').value=$('a_label').value=$('a_region').value=''}else $('accerr').textContent=j.error||'';
});
$('keyForm').addEventListener('submit',async e=>{
  e.preventDefault();$('keyerr').textContent='';
  const j=await call('/api/owner/key_create',{duration:$('k_dur').value,count:$('k_count').value,note:$('k_note').value});
  const box=$('newKeys');
  if(j.ok){box.textContent='';box.classList.remove('hide');box.appendChild(el('div','eyebrow','New keys'));
    j.keys.forEach(k=>{const r=el('div','row');const s=el('span','mono',k);s.style.flex='1';r.appendChild(s);r.appendChild(btn('Copy','line',()=>copy(k)));box.appendChild(r)});
    if(j.keys.length>1)box.appendChild(btn('Copy all','gold',()=>copy(j.keys.join('\n'))))}
  else $('keyerr').textContent=j.error||'';
});
(async()=>{const t=store.get('sa9r_owner');if(!t)return;TOKEN=t;try{const j=await api('/api/owner/overview');if(j.ok){data=j;start()}else signout()}catch(e){}})();
})();
</script>
</body>
</html>
'''


# =====================================================================================================
#  MAIN
# =====================================================================================================
async def supervisor():
    asyncio.create_task(web_serve())
    asyncio.create_task(tg_loop())
    POOL.sync()                                   # one login loop per account
    asyncio.create_task(POOL.janitor())           # releases idle accounts, serves the waiting line
    base = site_url.rstrip("/") if site_url else (f"http://{_local_ips()[0]}:{web_port}" if _local_ips() else f"http://127.0.0.1:{web_port}")
    try:                                          # the password goes to the screen only, never to the log file
        sys.__stdout__.write(f"[OWNER] panel: {base}/owner   password: {owner_password()}   (Telegram: /ownerpass)\n")
        sys.__stdout__.flush()
    except Exception:
        pass
    while True:
        await asyncio.sleep(600)
        SESS.cleanup()


def _single_instance():
    pid_file = os.path.join(HERE, "bot.pid")
    try:
        old = int(open(pid_file).read().strip())
        if old != os.getpid():
            os.kill(old, 0)
            print(f"[WARN] another copy of the bot is running (pid {old}) - two copies fight over the same account -> stopping it")
            import signal
            os.kill(old, signal.SIGTERM)
            time.sleep(1.5)
            try:
                os.kill(old, signal.SIGKILL)
            except Exception:
                pass
    except Exception:
        pass
    try:
        open(pid_file, "w").write(str(os.getpid()))
    except Exception:
        pass


def main():
    sys.stdout = _Tee(sys.stdout)
    sys.stderr = _Tee(sys.stderr)
    _log_raw(f"\n===== {VERSION} start {time.strftime('%Y-%m-%d %H:%M:%S')} =====")
    _env_report()
    print(f"SA9R MUSIC  {VERSION}   (log: bot_full.log)")
    _single_instance()
    load_libs()
    if ACCOUNTS.fresh and uid and pw:             # first start: the account from the settings becomes account a1
        ACCOUNTS.add(uid, pw, "main", None, ctl=True)
    if not ACCOUNTS.data:
        print("[POOL] no accounts yet. Add one from Telegram:  /addacc UID PASSWORD   (or set uid / pw at the top of this file)")
    try:
        asyncio.run(supervisor())
    except KeyboardInterrupt:
        print("\nbye")


# =====================================================================================================
#  EMBEDDED HELPER MODULES (compressed) - unpacked next to this file on the first run. Do not edit.
# =====================================================================================================
LIBS_B64 = (
    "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"
    "h9L9+bBFn+wPd5s/HXUvw2saoUM69wesaCqYy14QNu+c8c6YHmfUT95enIfvJtwZRu+d3Tu5dCd//cQFcGHssjslv7zp2fbD3UPz8vK+/3x/sn"
    "N33bFv73s/T48uo8AdPuPEn+nA7B399fV+p/vTu+kzDV3i0sAjLiMUDV1iXZ+lAq+wQ5W0iSrtLBrUxJsMer7340PYDh5otBgx3HQm9FH5YD/k"
    "cBd33wIJQU9+/Z4FMVH/duXufKDEGW4+BJsDrgJ5SvErCQP+t/Ofjr8gCHjn5zYNkaJ9bHMjh+IplwcBl/W6+U1igFP6uO7xW13fah1t7Ow0Om"
    "fym8fx2aAz7A21ldPR4d7W/dZH8cw3tu7fq9bO0cdDcWfvlXSrvNcajwf9fvfVUWCZgfV2cvBu4/WuemLdth7upq+3vdPG+OFxc7R7PHr1Zluz"
    "zoa7rx+n4af9Fe3Nu7v7Hflc+fR262i0dbxyc9M4O+29l82wdaq+Mie3t2+a20fX4bX3bqv/Zk/TxemRa965D4+9Q//DB+eh9coVt1/vvm/dnF"
    "7fPgzeX290Wzd6X2nvSMr6QWO97yr9h3V13Vx317fOtzZa193Wo9W7m6yfdNTGyjvvTG8cbb0ZbDQ62rumvzLc6Tx2tg4/ijfnrbOxenunWXfn"
    "3VP1JvDUcevtxuR1Ozw7PNzrv+5fK7sr79+o1sa+crfd1Zunrwd7zpuNxu7ma6Wnd6/fNXY/uecru/dn8sqnw7eHQ1U0371TzvxXbz9qj+GRcf"
    "zxVfvtB+Ox3zx5u7Fx3jkQj4/e9Cz9w4f355sHTePhdTPYDr3bzvjh9u3B4M3Knfbw8Pp1OPiw8zEIxc6bO9drqpYsnrw7eWeM5PFwpzc0d45l"
    "z2s7b1rHJ9rxlrU/HLzt3R03t3feqG/upxs9ozkVzx9boaRcf/gkvft4HT7u391Njna1xsc3H7TTxsP7R3f3/ceudLO+018xJge7E3l76/rUcj"
    "c25Ob2a+3csK573eNXjcO7dc/fOb9ZOT++P9x61Q9eTz7J1tsd/fZ2+8PkRN4y2/33/o3z1ne2d955u2ev1o9eKXd3gdJ5DPcNS7eOdbPVOtzV"
    "zLXZEaHFXPQxnn2LJ+5URI305KmVXKgRxdQoQ0MpCspbGGgjrq0g4AZ/CxtL46c/UZ3/hHeB4sv0rpQKV3zEOxfagm7ITwb9aP8isN1pt+v5oB"
    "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"
    "0eL3HteLCutxObl8CL1VhLdRs19FXhzpkPcpgwEGsn5sPCqzERe1JAHY1L3eEVxt6fb/kIoGMNm2q0zBJfrgMpodrKGdOOJsZ4jSpaTfQuS/pX"
    "/9ArITlI6TDXz8qnxtmTrPxz67OGX1OMih20eZcmNnGe7fPBs+9dTMeXEulLc+WJPzMny94/UUanU/dOIXWxqyo7siFl8iTLmF6BTfysuUnbKO"
    "KOP8l23MxuwxmzVFdp3EJjL8/qndVHTExfiLRis+bE6kwz9IzleNC4HjCmNNg2805d412fur3kqWvkn7rGk6UC26sYAkwBRyDH2lbOE/EihQeA"
    "66T9JM+vRc4Ri6VPoeqZmuCMc4KiLPJW0a+zJ0v5xQWblVYZzgD0WI9Q+8nSPHq0uM7g8Ojg5CDUGMiQqdCbpXl7GkrsQqfIdZ1rLoyhu0gWxl"
    "Tg3vOwDL1pyzRUHPfE7vsid/4Db3kaR+6FHd7Va8p7M+fKRALugZfmO7kvJd16xvgS9wa2O/8N+Slcjg+Z6kMuydikH41aHzLqxmORaWangvLE"
    "qcVOaWYbktRB2fJ8+kuBi7gNiQqT0L+bd/Lo8ixKEpiJx2FjXI81GaIlAmsdbtIKz/7OGB3EVaE0I5ZnPTTvCWvyvsPc8LjrIlE6F9cKQRBPMP"
    "8Ukwax8m1j/eZeT/Nmko2vkNjwNvMmlZ5OylaAi+GJ0Y3FQJMMrKVW4pYfsTmmWiprq6tCqvX4KTPpU6KHJwsF4m/h82no/xtp/X9tof//IPr/"
    "dYX+v7m+XjfXFwf4s9H/k+72Y+n/jbVmM6X/by3svz+k/p8n1uK/fvTdsfiOEdNsNJITDzz7p6ntB370m6XmspeWrN3XB3/fs452KU+SXe25ow"
    "nwgiyuin769g1u9wv4Z4V/3Xrxgn8zd1vioQkPp7UWlprW1p7jjzr7Uac3z9mP5y9esCg5mOXT3KBnrGpzi3408ceLXSoNf/CNYezgv7t1/Ldl"
    "vJ0axtYG/buLtWu1s6c6etUj1Uap7pg0LNRojZxg0+BBJHRdP7JH7pWtwb8/OtqqNnF6gXvudSYXPtkq99whpZtEjhioJiDZbK0ES3uuUS5Mn/"
    "LFYHZLbUzJR6rQJGOwcf3EWlb9abekazopEdlQUHCv6zzwScAXG4t5+lv/KQoJsHggMgPq2srPPNYTp+KC0zZN5gxZCfrGpFUBn3toX0h8Os8B"
    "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"
    "phNw=="
)

if __name__ == "__main__":
    main()
