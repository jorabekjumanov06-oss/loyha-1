#!/usr/bin/env python3
"""
Dunyo kutubxonasi - backend.

Faqat Python standart kutubxonasidan foydalanadi (pip install kerak emas).

  * Statik frontend (static/ papkasi)
  * /api/search  - Open Library, Google Books va Project Gutenberg'dan parallel qidiruv
  * /api/register, /api/login - ro'yxatdan o'tish va kirish
  * /api/my/books - har bir foydalanuvchining shaxsiy kitoblari va izohlari (data/users.json)
  * /api/catalog  - umumiy katalog (data/books.json), uni admin boshqaradi
"""
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DATA_FILE = os.environ.get("DATA_FILE", os.path.join(BASE_DIR, "data", "books.json"))

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
USERS_FILE = os.environ.get("USERS_FILE", os.path.join(BASE_DIR, "data", "users.json"))
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PW_EXPLICIT = "ADMIN_PASSWORD" in os.environ
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")
GOOGLE_API_KEY = os.environ.get("GOOGLE_BOOKS_API_KEY", "")  # ixtiyoriy

PER_PAGE = 20
HTTP_TIMEOUT = 8
CACHE_TTL = 600
MAX_BODY = 64 * 1024
TOKEN_TTL = 12 * 3600

GENRES = ["Dasturlash", "Kiberxavfsizlik", "Falsafa", "Badiiy adabiyot",
          "Tarix", "Fan va texnika", "Boshqa"]

# til kodi -> (Open Library MARC kodi, ISO 639-1)
LANGS = {
    "en": ("eng", "en"), "ru": ("rus", "ru"), "uz": ("uzb", "uz"),
    "tr": ("tur", "tr"), "de": ("ger", "de"), "fr": ("fre", "fr"),
    "es": ("spa", "es"),
}

GENRE_RULES = [
    ("Kiberxavfsizlik", ("cyber", "security", "cryptograph", "hacking", "malware",
                         "kriptograf", "xavfsizlik")),
    ("Dasturlash", ("program", "algorithm", "software", "computer", "python",
                    "javascript", "coding", "data structure", "dasturlash", "algoritm")),
    ("Falsafa", ("philosoph", "ethic", "metaphysic", "falsafa", "философ")),
    ("Tarix", ("histor", "biograph", "tarix", "истори")),
    ("Fan va texnika", ("science", "physics", "mathematic", "chemistry", "biology",
                        "engineering", "technology", "medicine")),
    ("Badiiy adabiyot", ("fiction", "novel", "poetry", "poems", "drama", "stories",
                         "literature", "roman", "adabiyot")),
]


# --------------------------------------------------------------------------
# Yordamchi funksiyalar
# --------------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", text).strip()


def book_key(title, authors):
    """Bir xil kitobni turli manbalarda aniqlash uchun kalit."""
    t = norm((title or "").split(":")[0])
    surname = ""
    if authors:
        a = authors[0]
        a = a.split(",")[0] if "," in a else a
        parts = norm(a).split()
        surname = parts[-1] if parts else ""
    return f"{t}|{surname}"


def infer_genre(subjects, title=""):
    text = " ".join(list(subjects or []) + [title or ""]).lower()
    for genre, words in GENRE_RULES:
        if any(w in text for w in words):
            return genre
    return "Boshqa"


def strip_html(text):
    text = re.sub(r"<\s*(br|/p|/div|/li)\s*/?>", "\n", text or "", flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def clean_str(value, limit):
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def clean_text(value, limit):
    if not isinstance(value, str):
        return ""
    return value.strip()[:limit]


def clean_url(value):
    value = clean_str(value, 1000)
    return value if re.match(r"^https?://", value, re.I) else ""


def https(url):
    return re.sub(r"^http://", "https://", url or "")


# --------------------------------------------------------------------------
# Tarmoq va kesh
# --------------------------------------------------------------------------
_cache = {}
_cache_lock = threading.Lock()


def fetch_json(url, timeout=HTTP_TIMEOUT):
    with _cache_lock:
        hit = _cache.get(url)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    req = urllib.request.Request(url, headers={
        "User-Agent": "DunyoKutubxonasi/2.0 (talabalar loyihasi)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    with _cache_lock:
        if len(_cache) > 200:
            _cache.clear()
        _cache[url] = (time.time(), data)
    return data


def describe_error(exc):
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            return "So'rovlar limiti tugadi, birozdan keyin urinib ko'ring"
        return f"Xizmat xato qaytardi (HTTP {exc.code})"
    if isinstance(exc, urllib.error.URLError):
        return "Xizmatga ulanib bo'lmadi (internetni tekshiring)"
    if isinstance(exc, TimeoutError) or "timed out" in str(exc):
        return "Javob kutish vaqti tugadi"
    return "Kutilmagan xato"


# --------------------------------------------------------------------------
# Qidiruv provayderlari. Har biri (items, has_more) qaytaradi.
# --------------------------------------------------------------------------
def search_open_library(q, page, lang):
    query = q
    if lang in LANGS:
        query += f" language:{LANGS[lang][0]}"
    params = {
        "q": query, "page": page, "limit": PER_PAGE,
        "fields": "key,title,author_name,first_publish_year,cover_i,subject,"
                  "language,number_of_pages_median,has_fulltext,ia",
    }
    data = fetch_json("https://openlibrary.org/search.json?" + urllib.parse.urlencode(params))
    items = []
    for d in data.get("docs", []):
        title = clean_str(d.get("title"), 300)
        if not title:
            continue
        subjects = [clean_str(s, 80) for s in (d.get("subject") or [])[:12]]
        links = []
        if d.get("key"):
            links.append({"name": "Open Library", "url": "https://openlibrary.org" + d["key"], "kind": "info"})
        if d.get("has_fulltext") and d.get("ia"):
            links.append({"name": "Internet Archive'da o'qish",
                          "url": "https://archive.org/details/" + d["ia"][0], "kind": "read"})
        items.append({
            "title": title,
            "authors": [clean_str(a, 120) for a in (d.get("author_name") or [])[:4]],
            "year": d.get("first_publish_year"),
            "cover": f"https://covers.openlibrary.org/b/id/{d['cover_i']}-M.jpg" if d.get("cover_i") else "",
            "description": "",
            "subjects": subjects,
            "pages": d.get("number_of_pages_median"),
            "languages": (d.get("language") or [])[:4],
            "links": links,
            "sources": ["Open Library"],
        })
    has_more = page * PER_PAGE < int(data.get("numFound", 0))
    return items, has_more


def search_google_books(q, page, lang):
    params = {"q": q, "startIndex": (page - 1) * PER_PAGE, "maxResults": PER_PAGE,
              "printType": "books"}
    if lang in LANGS:
        params["langRestrict"] = LANGS[lang][1]
    if GOOGLE_API_KEY:
        params["key"] = GOOGLE_API_KEY
    data = fetch_json("https://www.googleapis.com/books/v1/volumes?" + urllib.parse.urlencode(params))
    items = []
    for d in data.get("items", []):
        v = d.get("volumeInfo", {})
        title = clean_str(v.get("title"), 300)
        if not title:
            continue
        year = None
        m = re.match(r"(\d{4})", v.get("publishedDate") or "")
        if m:
            year = int(m.group(1))
        cover = https((v.get("imageLinks") or {}).get("thumbnail", "")).replace("&edge=curl", "")
        links = []
        if v.get("infoLink"):
            links.append({"name": "Google Books", "url": https(v["infoLink"]), "kind": "info"})
        access = d.get("accessInfo", {})
        if v.get("previewLink") and access.get("viewability") in ("PARTIAL", "ALL_PAGES"):
            links.append({"name": "Google Books'da ko'rib chiqish",
                          "url": https(v["previewLink"]), "kind": "read"})
        items.append({
            "title": title,
            "authors": [clean_str(a, 120) for a in (v.get("authors") or [])[:4]],
            "year": year,
            "cover": cover,
            "description": clean_text(strip_html(v.get("description")), 2500),
            "subjects": [clean_str(c, 80) for c in (v.get("categories") or [])[:6]],
            "pages": v.get("pageCount") or None,
            "languages": [v["language"]] if v.get("language") else [],
            "links": links,
            "sources": ["Google Books"],
        })
    has_more = (page * PER_PAGE) < int(data.get("totalItems", 0)) and bool(items)
    return items, has_more


def search_gutenberg(q, page, lang):
    params = {"search": q, "page": page}
    if lang in LANGS:
        params["languages"] = LANGS[lang][1]
    try:
        data = fetch_json("https://gutendex.com/books/?" + urllib.parse.urlencode(params))
    except urllib.error.HTTPError as e:
        if e.code == 404:  # sahifalar tugagan
            return [], False
        raise
    items = []
    for d in data.get("results", []):
        title = clean_str(d.get("title"), 300)
        if not title:
            continue
        authors = []
        for a in (d.get("authors") or [])[:4]:
            name = a.get("name", "")
            if "," in name:  # "Familiya, Ism" -> "Ism Familiya"
                last, first = [p.strip() for p in name.split(",", 1)]
                name = f"{first} {last}".strip()
            authors.append(clean_str(name, 120))
        fmt = d.get("formats") or {}
        links = [{"name": "Project Gutenberg",
                  "url": f"https://www.gutenberg.org/ebooks/{d['id']}", "kind": "info"}]
        read = fmt.get("text/html") or fmt.get("application/epub+zip")
        if read:
            links.append({"name": "Bepul o'qish / yuklab olish", "url": https(read), "kind": "read"})
        items.append({
            "title": title,
            "authors": authors,
            "year": None,
            "cover": https(fmt.get("image/jpeg", "")),
            "description": "",
            "subjects": [clean_str(s, 80) for s in (d.get("subjects") or [])[:8]],
            "pages": None,
            "languages": (d.get("languages") or [])[:4],
            "links": links,
            "sources": ["Project Gutenberg"],
        })
    return items, bool(data.get("next"))


PROVIDERS = {
    "openlibrary": ("Open Library", search_open_library),
    "google": ("Google Books", search_google_books),
    "gutenberg": ("Project Gutenberg", search_gutenberg),
}


def merge_results(batches):
    """Bir nechta manbadan kelgan natijalarni takrorlarsiz birlashtiradi."""
    merged = {}
    order = []
    for items in batches:
        for it in items:
            key = book_key(it["title"], it["authors"])
            if key not in merged:
                it["key"] = key
                merged[key] = it
                order.append(key)
                continue
            base = merged[key]
            for field in ("cover", "description", "year", "pages"):
                if not base.get(field) and it.get(field):
                    base[field] = it[field]
            for field in ("subjects", "languages"):
                for x in it.get(field, []):
                    if x not in base[field]:
                        base[field].append(x)
            for s in it["sources"]:
                if s not in base["sources"]:
                    base["sources"].append(s)
            urls = {l["url"] for l in base["links"]}
            base["links"].extend(l for l in it["links"] if l["url"] not in urls)
    result = [merged[k] for k in order]
    # bir necha manbada topilgan kitoblar yuqoriga (barqaror saralash)
    result.sort(key=lambda r: -len(r["sources"]))
    for r in result:
        r["genre"] = infer_genre(r["subjects"], r["title"])
    return result


def run_search(q, page, lang, source_ids):
    batches, status, has_more = [], {}, False
    with ThreadPoolExecutor(max_workers=len(source_ids)) as pool:
        futures = {sid: pool.submit(PROVIDERS[sid][1], q, page, lang) for sid in source_ids}
        for sid in source_ids:  # tartib doimiy bo'lishi uchun
            name = PROVIDERS[sid][0]
            try:
                items, more = futures[sid].result()
                batches.append(items)
                has_more = has_more or more
                status[sid] = {"name": name, "ok": True, "count": len(items)}
            except Exception as exc:  # bitta manba ishlamasa, qolganlari ishlayveradi
                status[sid] = {"name": name, "ok": False, "error": describe_error(exc)}
    return merge_results(batches), status, has_more


# --------------------------------------------------------------------------
# Parollar
# --------------------------------------------------------------------------
PBKDF2_ROUNDS = 200_000
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")


def hash_password(password, salt=None, rounds=None):
    salt = salt or secrets.token_bytes(16)
    rounds = rounds or PBKDF2_ROUNDS
    h = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
    return {"salt": salt.hex(), "hash": h.hex(), "rounds": rounds}


def verify_password(password, rec):
    h = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                            bytes.fromhex(rec["salt"]), rec["rounds"])
    return hmac.compare_digest(h.hex(), rec["hash"])


def read_json(path, key):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)[key]
    except FileNotFoundError:
        return None
    except (ValueError, KeyError):
        raise SystemExit(f"Xato: {path} fayli buzilgan. Uni o'chirib qayta ishga tushiring.")


def write_json(path, key, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({key: value}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def filter_books(books, q="", genre=""):
    q = norm(q)
    out = []
    for b in books:
        if genre and genre != "all" and b["genre"] != genre:
            continue
        if q and q not in norm(b["title"] + " " + " ".join(b["authors"])):
            continue
        out.append(b)
    return out


def with_key(book):
    return {**book, "key": book_key(book["title"], book["authors"])}


# --------------------------------------------------------------------------
# Umumiy katalog (admin boshqaradi, hamma ko'radi) - data/books.json
# --------------------------------------------------------------------------
SEED_BOOKS = [
    {"title": "Algoritmlar va ma'lumotlar tuzilmalari", "authors": ["T. Cormen va hammualliflar"],
     "genre": "Dasturlash",
     "description": "Daraxtlar, graflar, saralash va qidiruv algoritmlarining asosiy tamoyillari."},
    {"title": "Tarmoq va kiberxavfsizlik asoslari", "authors": ["W. Stallings"],
     "genre": "Kiberxavfsizlik",
     "description": "Tarmoq protokollari, shifrlash va tizim xavfsizligini ta'minlash usullari."},
    {"title": "Sun'iy intellekt etikasi", "authors": ["Ilmiy to'plam"], "genre": "Falsafa",
     "description": "Avtonom tizimlar, javobgarlik va zamonaviy texnologiyalarning falsafiy jihatlari."},
]


def new_book(data, origin):
    return {
        "id": uuid.uuid4().hex[:12],
        "title": data["title"], "authors": data["authors"], "genre": data["genre"],
        "description": data.get("description", ""), "cover": data.get("cover", ""),
        "year": data.get("year"), "pages": data.get("pages"),
        "subjects": data.get("subjects", []), "links": data.get("links", []),
        "origin": origin, "added": now_iso(), "comments": [],
    }


class Store:
    """Umumiy katalog."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        books = read_json(path, "books")
        if books is None:
            books = [new_book({**s, "genre": s["genre"]}, "admin") for s in SEED_BOOKS]
            write_json(path, "books", books)
        self.books = books

    def list(self, q="", genre=""):
        with self.lock:
            return filter_books(self.books, q, genre)

    def add(self, data):
        with self.lock:
            book = new_book(data, "admin")
            self.books.insert(0, book)
            write_json(self.path, "books", self.books)
            return book

    def delete(self, book_id):
        with self.lock:
            for b in self.books:
                if b["id"] == book_id:
                    self.books.remove(b)
                    write_json(self.path, "books", self.books)
                    return
        raise ApiError(404, "Kitob topilmadi")


# --------------------------------------------------------------------------
# Foydalanuvchilar va ularning shaxsiy kitoblari - data/users.json
# --------------------------------------------------------------------------
class UserStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.users = read_json(path, "users") or []

    def _save(self):
        write_json(self.path, "users", self.users)

    def _by_name(self, username):
        u = username.lower()
        for user in self.users:
            if user["username"].lower() == u:
                return user
        return None

    def get(self, user_id):
        with self.lock:
            for user in self.users:
                if user["id"] == user_id:
                    return user
        return None

    @staticmethod
    def public(user):
        return {"id": user["id"], "username": user["username"], "role": user["role"]}

    def create(self, username, password, role="user"):
        with self.lock:
            if self._by_name(username):
                raise ApiError(409, "Bu foydalanuvchi nomi band")
            user = {"id": uuid.uuid4().hex[:12], "username": username,
                    "password": hash_password(password), "role": role,
                    "created": now_iso(), "saved": []}
            self.users.append(user)
            self._save()
            return user

    def ensure_admin(self, username, password, force_password):
        with self.lock:
            user = self._by_name(username)
            if not user:
                self.create(username, password, "admin")
            elif force_password:
                user["password"] = hash_password(password)
                user["role"] = "admin"
                self._save()

    def authenticate(self, username, password):
        with self.lock:
            user = self._by_name(username)
        if not user:  # vaqt bo'yicha farqni yashirish uchun soxta tekshiruv
            hash_password(password, b"0" * 16)
            return None
        return user if verify_password(password, user["password"]) else None

    # --- shaxsiy kitoblar ---
    def saved(self, user, q="", genre=""):
        with self.lock:
            books = user["saved"]
            keys = {book_key(b["title"], b["authors"]): b["id"] for b in books}
            return [with_key(b) for b in filter_books(books, q, genre)], len(books), keys

    def save_book(self, user, data):
        with self.lock:
            key = book_key(data["title"], data["authors"])
            for b in user["saved"]:
                if book_key(b["title"], b["authors"]) == key:
                    return b, True
            book = new_book(data, "saved")
            user["saved"].insert(0, book)
            self._save()
            return book, False

    def _book(self, user, book_id):
        for b in user["saved"]:
            if b["id"] == book_id:
                return b
        raise ApiError(404, "Kitob sizning ro'yxatingizda topilmadi")

    def remove_book(self, user, book_id):
        with self.lock:
            user["saved"].remove(self._book(user, book_id))
            self._save()

    def add_comment(self, user, book_id, text):
        with self.lock:
            c = {"id": uuid.uuid4().hex[:8], "text": text, "created": now_iso()}
            self._book(user, book_id)["comments"].append(c)
            self._save()
            return c

    def delete_comment(self, user, book_id, comment_id):
        with self.lock:
            book = self._book(user, book_id)
            before = len(book["comments"])
            book["comments"] = [c for c in book["comments"] if c["id"] != comment_id]
            if len(book["comments"]) == before:
                raise ApiError(404, "Izoh topilmadi")
            self._save()


store = None   # umumiy katalog
users = None   # foydalanuvchilar
_sessions = {}  # token -> (user_id, tugash vaqti)
_sessions_lock = threading.Lock()
_fails = {}     # (ip, username) -> [vaqtlar]
_fails_lock = threading.Lock()


# --------------------------------------------------------------------------
# Kiruvchi ma'lumotlarni tekshirish
# --------------------------------------------------------------------------
def validate_book(data, require_genre=True):
    title = clean_str(data.get("title"), 300)
    if not title:
        raise ApiError(400, "Kitob nomini kiriting")
    authors = data.get("authors")
    if isinstance(authors, str):
        authors = re.split(r"[,;]", authors)
    authors = [clean_str(a, 120) for a in (authors or []) if isinstance(a, str)]
    authors = [a for a in authors if a][:6]
    if not authors:
        raise ApiError(400, "Muallifni kiriting")
    genre = data.get("genre")
    if genre not in GENRES:
        if require_genre and genre is not None:
            raise ApiError(400, "Noto'g'ri janr")
        genre = "Boshqa"

    def to_int(v, lo, hi):
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
        return v if lo <= v <= hi else None

    links = []
    for l in (data.get("links") or [])[:6]:
        if isinstance(l, dict) and clean_url(l.get("url")):
            links.append({"name": clean_str(l.get("name"), 80) or "Havola",
                          "url": clean_url(l.get("url")),
                          "kind": "read" if l.get("kind") == "read" else "info"})
    return {
        "title": title, "authors": authors, "genre": genre,
        "description": clean_text(data.get("description"), 3000),
        "cover": clean_url(data.get("cover")),
        "year": to_int(data.get("year"), 0, 2100),
        "pages": to_int(data.get("pages"), 1, 100000),
        "subjects": [clean_str(s, 80) for s in (data.get("subjects") or [])[:12] if isinstance(s, str)],
        "links": links,
    }


def validate_credentials(data, registering):
    username = clean_str(data.get("username"), 60)
    password = data.get("password")
    if not isinstance(password, str):
        password = ""
    if registering:
        if not USERNAME_RE.match(username):
            raise ApiError(400, "Foydalanuvchi nomi 3-30 ta belgi: lotin harflari, raqam, _ . -")
        if not 6 <= len(password) <= 128:
            raise ApiError(400, "Parol kamida 6 ta belgidan iborat bo'lishi kerak")
    elif not username or not password:
        raise ApiError(400, "Foydalanuvchi nomi va parolni kiriting")
    return username, password


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
class Handler(SimpleHTTPRequestHandler):
    server_version = "DunyoKutubxonasi/3.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=STATIC_DIR, **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, fmt, *args):
        if self.path.startswith("/api/") or self.path == "/":
            super().log_message(fmt, *args)

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self.handle_api("GET")
        super().do_GET()

    def do_POST(self):
        self.handle_api("POST")

    def do_DELETE(self):
        self.handle_api("DELETE")

    def handle_api(self, method):
        try:
            if not self.path.startswith("/api/"):
                raise ApiError(404, "Topilmadi")
            url = urllib.parse.urlsplit(self.path)
            parts = [urllib.parse.unquote(p) for p in url.path.split("/") if p][1:]
            qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            status, payload = self.dispatch(method, parts, qs)
        except ApiError as e:
            status, payload = e.status, {"error": e.message}
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            traceback.print_exc()
            status, payload = 500, {"error": "Serverda ichki xato yuz berdi"}
        self.send_json(payload, status)

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ApiError(413, "So'rov juda katta")
        if length == 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            raise ApiError(400, "JSON noto'g'ri")
        if not isinstance(data, dict):
            raise ApiError(400, "JSON obyekt bo'lishi kerak")
        return data

    # --- sessiya ---
    def token(self):
        h = self.headers.get("Authorization", "")
        return h[7:] if h.startswith("Bearer ") else ""

    def current_user(self):
        t = self.token()
        if not t:
            return None
        with _sessions_lock:
            sess = _sessions.get(t)
            if sess and sess[1] <= time.time():
                _sessions.pop(t, None)
                sess = None
        return users.get(sess[0]) if sess else None

    def require_user(self):
        user = self.current_user()
        if not user:
            raise ApiError(401, "Avval tizimga kiring")
        return user

    def require_admin(self):
        user = self.require_user()
        if user["role"] != "admin":
            raise ApiError(403, "Bu amal faqat administrator uchun")
        return user

    def start_session(self, user):
        token = secrets.token_urlsafe(32)
        with _sessions_lock:
            _sessions[token] = (user["id"], time.time() + TOKEN_TTL)
        return {"token": token, "user": users.public(user)}

    def check_throttle(self, username):
        key = (self.client_address[0], username.lower())
        with _fails_lock:
            recent = [t for t in _fails.get(key, []) if t > time.time() - 300]
            _fails[key] = recent
        if len(recent) >= 5:
            raise ApiError(429, "Juda ko'p noto'g'ri urinish. 5 daqiqadan keyin qayta urinib ko'ring")
        return key

    # --- yo'naltirish ---
    def dispatch(self, method, parts, qs):
        route = parts[0] if parts else ""

        if route == "health" and method == "GET":
            return 200, {"ok": True}

        if route == "config" and method == "GET":
            user = self.current_user()
            return 200, {"genres": GENRES, "user": users.public(user) if user else None}

        if route == "register" and method == "POST":
            username, password = validate_credentials(self.read_body(), registering=True)
            user = users.create(username, password)
            return 201, self.start_session(user)

        if route == "login" and method == "POST":
            username, password = validate_credentials(self.read_body(), registering=False)
            key = self.check_throttle(username)
            user = users.authenticate(username, password)
            if not user:
                with _fails_lock:
                    _fails.setdefault(key, []).append(time.time())
                raise ApiError(403, "Foydalanuvchi nomi yoki parol noto'g'ri")
            with _fails_lock:
                _fails.pop(key, None)
            return 200, self.start_session(user)

        if route == "logout" and method == "POST":
            with _sessions_lock:
                _sessions.pop(self.token(), None)
            return 200, {"ok": True}

        if route == "search" and method == "GET":
            return self.api_search(qs)

        if route == "catalog":
            return self.api_catalog(method, parts[1:], qs)

        if route == "my" and parts[1:2] == ["books"]:
            return self.api_my_books(method, parts[2:], qs)

        raise ApiError(404, "API manzili topilmadi")

    def api_search(self, qs):
        q = clean_str(qs.get("q"), 200)
        if len(q) < 2:
            raise ApiError(400, "Kamida 2 ta belgi kiriting")
        try:
            page = max(1, min(int(qs.get("page", 1)), 50))
        except ValueError:
            page = 1
        lang = qs.get("lang", "")
        wanted = [s for s in qs.get("sources", "").split(",") if s in PROVIDERS] or list(PROVIDERS)
        results, status, has_more = run_search(q, page, lang, wanted)
        return 200, {"query": q, "page": page, "results": results,
                     "sources": status, "has_more": has_more}

    def api_catalog(self, method, rest, qs):
        if not rest and method == "GET":
            return 200, {"books": [with_key(b) for b in store.list(qs.get("q", ""), qs.get("genre", ""))],
                         "total": len(store.books)}
        if not rest and method == "POST":
            self.require_admin()
            return 201, {"book": store.add(validate_book(self.read_body()))}
        if len(rest) == 1 and method == "DELETE":
            self.require_admin()
            store.delete(rest[0])
            return 200, {"ok": True}
        raise ApiError(404, "API manzili topilmadi")

    def api_my_books(self, method, rest, qs):
        user = self.require_user()

        if not rest and method == "GET":
            books, total, keys = users.saved(user, qs.get("q", ""), qs.get("genre", ""))
            return 200, {"books": books, "total": total, "keys": keys}

        if not rest and method == "POST":
            data = validate_book(self.read_body(), require_genre=False)
            book, duplicate = users.save_book(user, data)
            return (200 if duplicate else 201), {"book": with_key(book), "duplicate": duplicate}

        if len(rest) == 1 and method == "DELETE":
            users.remove_book(user, rest[0])
            return 200, {"ok": True}

        if len(rest) == 2 and rest[1] == "comments" and method == "POST":
            text = clean_text(self.read_body().get("text"), 500)
            if not text:
                raise ApiError(400, "Izoh bo'sh bo'lmasligi kerak")
            return 201, {"comment": users.add_comment(user, rest[0], text)}

        if len(rest) == 3 and rest[1] == "comments" and method == "DELETE":
            users.delete_comment(user, rest[0], rest[2])
            return 200, {"ok": True}

        raise ApiError(404, "API manzili topilmadi")


def make_server(host=HOST, port=PORT):
    global store, users
    if store is None:
        store = Store(DATA_FILE)
    if users is None:
        users = UserStore(USERS_FILE)
    users.ensure_admin(ADMIN_USERNAME, ADMIN_PASSWORD, ADMIN_PW_EXPLICIT)
    return ThreadingHTTPServer((host, port), Handler)


def main():
    try:
        server = make_server()
    except OSError as e:
        raise SystemExit(f"Server ishga tushmadi: {e}\n"
                         f"Port {PORT} band bo'lsa: PORT=8080 python server.py")
    print(f"Dunyo kutubxonasi ishga tushdi: http://{HOST}:{PORT}")
    if not ADMIN_PW_EXPLICIT:
        print(f"Administrator: {ADMIN_USERNAME} / {ADMIN_PASSWORD}  "
              f"(o'zgartirish: ADMIN_PASSWORD=yangi_parol python server.py)")
    print("To'xtatish: Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer to'xtatildi.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
