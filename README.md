# Dunyo kutubxonasi

Bitta qidiruv oynasidan uchta xalqaro kutubxonada kitob izlaydigan veb-ilova:
**Open Library**, **Google Books** va **Project Gutenberg** (bepul o'qish mumkin bo'lgan kitoblar).
Har bir foydalanuvchi ro'yxatdan o'tib, o'zining shaxsiy kitoblar ro'yxatini yuritadi.

## Ishga tushirish

Faqat **Python 3.8+** kerak. Hech narsa o'rnatish shart emas (`pip install` yo'q), internet esa qidiruv uchun kerak.

```bash
cd dunyo_kutubxonasi
python server.py        # yoki: python3 server.py
```

Brauzerda oching: **http://127.0.0.1:8000**

| Sozlash | Buyruq |
|---|---|
| Boshqa port | `PORT=8080 python server.py` (Windows PowerShell: `$env:PORT=8080; python server.py`) |
| Admin parolini o'zgartirish | `ADMIN_PASSWORD=yangi_parol python server.py` |
| Google Books kaliti (ixtiyoriy, limit oshadi) | `GOOGLE_BOOKS_API_KEY=... python server.py` |

Birinchi ishga tushishda administrator akkaunti yaratiladi: login `admin`, parol `admin123`.
Parolni `ADMIN_PASSWORD` bilan o'zgartiring.

## Foydalanuvchilar

- **Ro'yxatdan o'tish**: foydalanuvchi nomi (3-30 ta lotin harfi, raqam, `_ . -`) va parol (kamida 6 ta belgi).
- **Shaxsiy ro'yxat ("Mening kitoblarim")**: internetdan yoki katalogdan topilgan kitobni saqlaysiz.
  Ro'yxat faqat sizga ko'rinadi, boshqa foydalanuvchilar uni ko'rmaydi va o'zgartira olmaydi.
- **Olib tashlash**: saqlangan kitobni istalgan vaqt faqat o'z ro'yxatingizdan olib tashlaysiz
  (boshqalarning ro'yxatiga ta'sir qilmaydi).
- **Shaxsiy izohlar**: har bir saqlangan kitobga eslatma yozasiz, u faqat sizga ko'rinadi.
- **Katalog**: umumiy kitoblar ro'yxati. Uni faqat administrator to'ldiradi va o'chiradi, hamma ko'radi.
- Sessiya brauzerda saqlanadi (sahifani yangilasangiz chiqib ketmaysiz). Server qayta ishga tushsa, qaytadan kirish kerak.

## Imkoniyatlar

- Uch manbadan parallel qidiruv; bir kitob bir necha manbada chiqsa, bitta kartada birlashadi
- Tilni tanlash va "Yana ko'rsatish" bilan keyingi sahifalar
- Bitta manba ishlamasa, qolganlari natija beraveradi, qaysi manba xato bergani ko'rsatiladi
- Kitob oynasi: muqova, tavsif, mavzular, "o'qish" va manba havolalari
- Janr bo'yicha filtr va ro'yxat ichida qidiruv

## Xavfsizlik

- Parollar ochiq holda saqlanmaydi: har biri tasodifiy "tuz" bilan PBKDF2-SHA256 (200 000 marta) orqali xeshlanadi
- Ketma-ket 5 marta noto'g'ri parol kiritilsa, 5 daqiqaga bloklanadi
- Har bir foydalanuvchining ma'lumotiga faqat o'z tokeni bilan kiriladi; admin amallari alohida tekshiriladi
- Barcha matn ekranga chiqarilganda tozalanadi (XSS yo'q); faqat `static/` papkasi tashqaridan ochiq

## Tuzilma

```
dunyo_kutubxonasi/
├── server.py            backend (HTTP server, API, qidiruv, foydalanuvchilar)
├── static/              frontend (index.html, style.css, app.js)
├── data/
│   ├── users.json       foydalanuvchilar va ularning kitoblari (avtomatik yaratiladi)
│   └── books.json       umumiy katalog (avtomatik yaratiladi)
└── tests/test_server.py
```

`data/` papkasini nusxalab qo'ysangiz, barcha akkaunt va kitoblar ko'chadi.

## API

| Metod va manzil | Kim uchun | Tavsif |
|---|---|---|
| `GET /api/search?q=...&page=1&lang=uz&sources=openlibrary,google,gutenberg` | hamma | Internetdan qidirish |
| `GET /api/catalog?q=...&genre=...` | hamma | Umumiy katalog |
| `POST /api/register`, `POST /api/login`, `POST /api/logout` | hamma | Ro'yxatdan o'tish, kirish, chiqish |
| `GET /api/config` | hamma | Janrlar va joriy foydalanuvchi |
| `GET /api/my/books` | kirgan user | Shaxsiy ro'yxat |
| `POST /api/my/books` | kirgan user | Kitobni ro'yxatga saqlash |
| `DELETE /api/my/books/<id>` | kirgan user | Kitobni o'z ro'yxatidan olib tashlash |
| `POST /api/my/books/<id>/comments` | kirgan user | Shaxsiy izoh qo'shish |
| `DELETE /api/my/books/<id>/comments/<comment_id>` | kirgan user | Izohni o'chirish |
| `POST /api/catalog` | admin | Katalogga kitob qo'shish |
| `DELETE /api/catalog/<id>` | admin | Katalogdan o'chirish |

## Testlar

```bash
python -m unittest discover -s tests -v
```

Testlar internetsiz ishlaydi (tashqi API javoblari soxtalashtiriladi). Ular ro'yxatdan o'tish, parol,
foydalanuvchilar ma'lumoti bir-biridan ajratilganini va admin huquqlarini tekshiradi.
