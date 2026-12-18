"""Backend testlari. Internet kerak emas: tashqi API javoblari soxtalashtiriladi.
Ishga tushirish:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server  # noqa: E402

OL = {"numFound": 40, "docs": [
    {"key": "/works/OL1W", "title": "Introduction to Algorithms", "author_name": ["Thomas H. Cormen"],
     "first_publish_year": 1990, "cover_i": 123, "subject": ["Algorithms", "Computer science"],
     "language": ["eng"], "number_of_pages_median": 1292, "has_fulltext": True, "ia": ["introalgo"]},
    {"key": "/works/OL2W", "title": "Cryptography Basics", "author_name": ["A. Author"], "subject": ["Cryptography"]},
]}
GB = {"totalItems": 100, "items": [
    {"volumeInfo": {"title": "Introduction to Algorithms", "authors": ["Thomas H. Cormen"],
                    "description": "<p>Katta <b>kitob</b> &amp; ajoyib.</p>", "publishedDate": "2009-07-31",
                    "imageLinks": {"thumbnail": "http://books.google.com/x.jpg&edge=curl"},
                    "infoLink": "http://books.google.com/info", "previewLink": "http://books.google.com/prev",
                    "language": "en", "categories": ["Computers"]},
     "accessInfo": {"viewability": "PARTIAL"}}]}
GUT = {"next": None, "results": [
    {"id": 84, "title": "Frankenstein", "authors": [{"name": "Shelley, Mary Wollstonecraft"}],
     "subjects": ["Science fiction"], "languages": ["en"],
     "formats": {"image/jpeg": "http://www.gutenberg.org/cover.jpg", "text/html": "http://www.gutenberg.org/84.html"}}]}


def fake_fetch(url, timeout=8):
    if "openlibrary" in url:
        return OL
    if "googleapis" in url:
        if "FAIL" in url:
            raise urllib.error.URLError("no net")
        return GB
    if "gutendex" in url:
        return GUT
    raise AssertionError(url)


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        server.PBKDF2_ROUNDS = 1000  # testlar tez ishlashi uchun
        server.store = server.Store(os.path.join(cls.tmp.name, "books.json"))
        cls.users_path = os.path.join(cls.tmp.name, "users.json")
        server.users = server.UserStore(cls.users_path)
        server.fetch_json = fake_fetch
        server.ADMIN_USERNAME = "admin"
        server.ADMIN_PASSWORD = "secret"
        cls.srv = server.make_server("127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        server._fails.clear()

    # ---- yordamchilar
    def call(self, method, path, body=None, token=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def register(self, name, password="parol123"):
        status, data = self.call("POST", "/api/register", {"username": name, "password": password})
        self.assertEqual(status, 201, data)
        return data["token"]

    def admin_token(self):
        return self.call("POST", "/api/login", {"username": "admin", "password": "secret"})[1]["token"]

    BOOK = {"title": "Introduction to Algorithms", "authors": ["Thomas H. Cormen"], "genre": "Dasturlash"}

    # ---- ro'yxatdan o'tish va kirish
    def test_register_validation(self):
        for body in ({"username": "ab", "password": "parol123"},
                     {"username": "bad name!", "password": "parol123"},
                     {"username": "validuser", "password": "123"},
                     {"username": "", "password": ""}):
            self.assertEqual(self.call("POST", "/api/register", body)[0], 400, body)

    def test_register_duplicate_case_insensitive(self):
        self.register("Dilnoza")
        status, data = self.call("POST", "/api/register", {"username": "dilnoza", "password": "parol123"})
        self.assertEqual(status, 409)
        self.assertEqual(self.call("POST", "/api/register", {"username": "ADMIN", "password": "parol123"})[0], 409)

    def test_login_and_config(self):
        self.register("Sardor")
        self.assertEqual(self.call("POST", "/api/login", {"username": "sardor", "password": "xato"})[0], 403)
        self.assertEqual(self.call("POST", "/api/login", {"username": "yoq", "password": "xato"})[0], 403)
        status, data = self.call("POST", "/api/login", {"username": "SARDOR", "password": "parol123"})
        self.assertEqual(status, 200)
        self.assertEqual(data["user"]["username"], "Sardor")
        self.assertEqual(data["user"]["role"], "user")
        cfg = self.call("GET", "/api/config", token=data["token"])[1]
        self.assertEqual(cfg["user"]["username"], "Sardor")
        self.assertIsNone(self.call("GET", "/api/config")[1]["user"])
        self.assertIsNone(self.call("GET", "/api/config", token="soxta")[1]["user"])

    def test_login_throttle(self):
        self.register("Throttle1")
        for _ in range(5):
            self.assertEqual(self.call("POST", "/api/login", {"username": "throttle1", "password": "x"})[0], 403)
        self.assertEqual(self.call("POST", "/api/login", {"username": "throttle1", "password": "parol123"})[0], 429)

    def test_logout_invalidates_token(self):
        token = self.register("Chiquvchi")
        self.assertEqual(self.call("GET", "/api/my/books", token=token)[0], 200)
        self.call("POST", "/api/logout", token=token)
        self.assertEqual(self.call("GET", "/api/my/books", token=token)[0], 401)

    def test_password_not_stored_in_plain_text(self):
        self.register("Maxfiy", "juda-maxfiy-parol")
        with open(self.users_path, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("juda-maxfiy-parol", raw)
        self.assertIn('"salt"', raw)

    # ---- shaxsiy kitoblar
    def test_my_books_require_login(self):
        self.assertEqual(self.call("GET", "/api/my/books")[0], 401)
        self.assertEqual(self.call("POST", "/api/my/books", self.BOOK)[0], 401)
        self.assertEqual(self.call("DELETE", "/api/my/books/x")[0], 401)

    def test_users_see_only_their_own_books(self):
        a = self.register("Alisher")
        b = self.register("Bobur")
        status, res = self.call("POST", "/api/my/books", self.BOOK, a)
        self.assertEqual(status, 201)
        book_id = res["book"]["id"]

        mine_a = self.call("GET", "/api/my/books", token=a)[1]
        self.assertEqual([x["id"] for x in mine_a["books"]], [book_id])
        self.assertEqual(list(mine_a["keys"].values()), [book_id])

        mine_b = self.call("GET", "/api/my/books", token=b)[1]
        self.assertEqual((mine_b["books"], mine_b["total"], mine_b["keys"]), ([], 0, {}))

        # Bobur Alisherning kitobini o'chira olmaydi, izoh qo'sha olmaydi
        self.assertEqual(self.call("DELETE", f"/api/my/books/{book_id}", token=b)[0], 404)
        self.assertEqual(self.call("POST", f"/api/my/books/{book_id}/comments", {"text": "x"}, b)[0], 404)
        self.assertEqual(len(self.call("GET", "/api/my/books", token=a)[1]["books"]), 1)

    def test_save_duplicate_and_remove(self):
        t = self.register("Malika")
        status, first = self.call("POST", "/api/my/books", self.BOOK, t)
        self.assertEqual((status, first["duplicate"]), (201, False))
        status, again = self.call("POST", "/api/my/books", {**self.BOOK, "title": "introduction to algorithms"}, t)
        self.assertEqual((status, again["duplicate"]), (200, True))
        self.assertEqual(self.call("GET", "/api/my/books", token=t)[1]["total"], 1)

        self.assertEqual(self.call("DELETE", f"/api/my/books/{first['book']['id']}", token=t)[0], 200)
        data = self.call("GET", "/api/my/books", token=t)[1]
        self.assertEqual((data["total"], data["keys"]), (0, {}))
        self.assertEqual(self.call("DELETE", f"/api/my/books/{first['book']['id']}", token=t)[0], 404)

    def test_removal_does_not_affect_other_users_copy(self):
        a, b = self.register("Aziza"), self.register("Behzod")
        ida = self.call("POST", "/api/my/books", self.BOOK, a)[1]["book"]["id"]
        self.call("POST", "/api/my/books", self.BOOK, b)
        self.call("DELETE", f"/api/my/books/{ida}", token=a)
        self.assertEqual(self.call("GET", "/api/my/books", token=a)[1]["total"], 0)
        self.assertEqual(self.call("GET", "/api/my/books", token=b)[1]["total"], 1)

    def test_personal_comments(self):
        t = self.register("Izohchi")
        bid = self.call("POST", "/api/my/books", self.BOOK, t)[1]["book"]["id"]
        status, c = self.call("POST", f"/api/my/books/{bid}/comments", {"text": "<b>zo'r</b>"}, t)
        self.assertEqual(status, 201)
        self.assertEqual(self.call("POST", f"/api/my/books/{bid}/comments", {"text": "  "}, t)[0], 400)
        book = self.call("GET", "/api/my/books", token=t)[1]["books"][0]
        self.assertEqual(len(book["comments"]), 1)
        self.assertEqual(self.call("DELETE", f"/api/my/books/{bid}/comments/{c['comment']['id']}", token=t)[0], 200)
        self.assertEqual(self.call("DELETE", f"/api/my/books/{bid}/comments/yoq", token=t)[0], 404)

    def test_my_books_filter(self):
        t = self.register("Filtrchi")
        self.call("POST", "/api/my/books", self.BOOK, t)
        self.call("POST", "/api/my/books", {"title": "Falsafa kitobi", "authors": "Ibn Sino", "genre": "Falsafa"}, t)
        self.assertEqual(len(self.call("GET", "/api/my/books?genre=Falsafa", token=t)[1]["books"]), 1)
        data = self.call("GET", "/api/my/books?q=cormen", token=t)[1]
        self.assertEqual((len(data["books"]), data["total"], len(data["keys"])), (1, 2, 2))

    def test_persistence_across_restart(self):
        t = self.register("Doimiy", "doimiy-parol")
        self.call("POST", "/api/my/books", self.BOOK, t)
        reloaded = server.UserStore(self.users_path)
        user = reloaded.authenticate("doimiy", "doimiy-parol")
        self.assertIsNotNone(user)
        self.assertEqual(len(user["saved"]), 1)
        self.assertIsNone(reloaded.authenticate("doimiy", "boshqa"))

    # ---- katalog va admin
    def test_catalog_public_admin_managed(self):
        status, data = self.call("GET", "/api/catalog")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["total"], 3)
        self.assertTrue(all("key" in b for b in data["books"]))
        self.assertEqual(len(self.call("GET", "/api/catalog?genre=Falsafa")[1]["books"]), 1)

        book = {"title": "Yangi kitob", "authors": "A. Muallif, B. Muallif", "genre": "Tarix", "year": "2020"}
        user_token = self.register("Oddiy")
        self.assertEqual(self.call("POST", "/api/catalog", book)[0], 401)
        self.assertEqual(self.call("POST", "/api/catalog", book, user_token)[0], 403)

        admin = self.admin_token()
        status, res = self.call("POST", "/api/catalog", book, admin)
        self.assertEqual(status, 201)
        self.assertEqual(res["book"]["authors"], ["A. Muallif", "B. Muallif"])
        self.assertEqual(self.call("POST", "/api/catalog", {**book, "genre": "Yo'q"}, admin)[0], 400)
        self.assertEqual(self.call("DELETE", f"/api/catalog/{res['book']['id']}", token=user_token)[0], 403)
        self.assertEqual(self.call("DELETE", f"/api/catalog/{res['book']['id']}", token=admin)[0], 200)
        self.assertEqual(self.call("DELETE", f"/api/catalog/{res['book']['id']}", token=admin)[0], 404)

    def test_user_can_save_catalog_book_to_own_list(self):
        t = self.register("Katalogchi")
        item = self.call("GET", "/api/catalog")[1]["books"][0]
        self.assertEqual(self.call("POST", "/api/my/books", item, t)[0], 201)
        mine = self.call("GET", "/api/my/books", token=t)[1]
        self.assertIn(item["key"], mine["keys"])

    # ---- qidiruv
    def test_search_merges_sources(self):
        status, data = self.call("GET", "/api/search?q=algorithms")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["results"]), 3)
        first = data["results"][0]
        self.assertEqual(sorted(first["sources"]), ["Google Books", "Open Library"])
        self.assertEqual(first["description"], "Katta kitob & ajoyib.")
        self.assertTrue(first["cover"].startswith("https://"))
        self.assertEqual(first["genre"], "Dasturlash")
        self.assertEqual({l["kind"] for l in first["links"]}, {"info", "read"})
        gut = [r for r in data["results"] if r["title"] == "Frankenstein"][0]
        self.assertEqual(gut["authors"], ["Mary Wollstonecraft Shelley"])
        self.assertTrue(data["has_more"])

    def test_search_key_matches_saved_key(self):
        t = self.register("Qidiruvchi")
        item = self.call("GET", "/api/search?q=algorithms")[1]["results"][0]
        self.call("POST", "/api/my/books", item, t)
        keys = self.call("GET", "/api/my/books", token=t)[1]["keys"]
        self.assertIn(item["key"], keys)

    def test_search_survives_one_source_failing(self):
        status, data = self.call("GET", "/api/search?q=FAIL")
        self.assertEqual(status, 200)
        self.assertFalse(data["sources"]["google"]["ok"])
        self.assertTrue(data["sources"]["openlibrary"]["ok"])
        self.assertGreater(len(data["results"]), 0)

    def test_search_validation(self):
        self.assertEqual(self.call("GET", "/api/search?q=a")[0], 400)
        data = self.call("GET", "/api/search?q=python&sources=gutenberg")[1]
        self.assertEqual(list(data["sources"]), ["gutenberg"])

    # ---- statik fayllar
    def test_static_and_safety(self):
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn("Dunyo kutubxonasi", r.read().decode())
        for path in ("/server.py", "/data/users.json", "/data/books.json", "/../server.py"):
            try:
                urllib.request.urlopen(self.base + path)
                self.fail(path + " ochiq bo'lib qolgan")
            except urllib.error.HTTPError as e:
                self.assertEqual(e.code, 404)
        self.assertEqual(self.call("GET", "/api/nothing")[0], 404)


if __name__ == "__main__":
    unittest.main()
