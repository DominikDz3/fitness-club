# Booking Service — LAB1, LAB2 i LAB3

Czwarta usługa w systemie zarządzania klubem fitness. Obsługuje zapisy członków na zajęcia grupowe, rezygnacje, potwierdzanie obecności i listę rezerwową. Dane są zapisywane w SQLite, a odczyt pojedynczego zapisu korzysta z cache Redis. Od LAB3 usługa rejestruje się w Eurece jako `BOOKING-SERVICE` i przy zapisie sprawdza zajęcia w Class Service oraz karnet w Membership Service (sekcja „Etap LAB3” na końcu pliku oraz główny [README](../README.md)).

## Uruchomienie i testy

Wymagania: Python 3.12 lub nowszy, PowerShell. Otwórz terminal w katalogu `booking-service`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8104
```

W drugim terminalu: `Invoke-RestMethod http://localhost:8104/health`. Dokumentacja: [Swagger UI](http://localhost:8104/docs). Zatrzymanie serwera: `Ctrl+C`. Nie trzeba aktywować środowiska. Nazwa usługi: `booking-service`, port `8104`.

## 1. Problem i granice

### 1.1. Problem
Zajęcia grupowe mają ograniczoną liczbę miejsc. Bez jednego miejsca, w którym zapisuje się uczestników, recepcja nie wie, kto ma miejsce na zajęciach, a kto czeka. Ta sama osoba zapisuje się kilka razy, rezygnacja nie zwalnia miejsca dla kolejnej osoby, a osoby z listy rezerwowej są pomijane przez tych, którzy zapisali się później.

### 1.2. Użytkownicy
Członek klubu (zapisuje się na zajęcia i rezygnuje), recepcja (zapisuje członków, odwołuje zapisy, potwierdza obecność na zajęciach), trener (sprawdza listę uczestników i listę rezerwową), inne usługi systemu (w przyszłości np. raporty frekwencji).

### 1.3. Usługa odpowiada za
- zapisy członków na zajęcia grupowe i ich status,
- listę rezerwową zajęć i kolejność osób na niej,
- awans z listy rezerwowej po rezygnacji osoby z potwierdzonym miejscem,
- potwierdzanie obecności na zajęciach.

### 1.4. Usługa nie odpowiada za
- zajęcia grupowe, ich termin i limit miejsc (Class Service — przechowujemy tylko `class_id`),
- karnety i ich ważność (Membership Service — przechowujemy tylko `membership_id`),
- trenerów i ich grafik (Trainer Service), płatności i dane osobowe członków.

### 1.5. Pojęcia domenowe
- **Zapis** — zgłoszenie członka (przez jego karnet `membership_id`) na konkretne zajęcia `class_id`.
- **Potwierdzony zapis** (`confirmed`) — członek ma miejsce na zajęciach.
- **Lista rezerwowa** (`waitlisted`) — członek czeka na zwolnienie miejsca; kolejność wyznacza czas zapisu `created_at`.
- **Awans z listy rezerwowej** — po rezygnacji osoby z potwierdzonym miejscem pierwsza osoba z listy rezerwowej tych samych zajęć dostaje miejsce (`confirmed`).
- **Aktywny zapis** — zapis w statusie `confirmed` lub `waitlisted`; członek może mieć tylko jeden aktywny zapis na te same zajęcia.
- **Obecność** (`attended`) — członek z potwierdzonym miejscem był na zajęciach.

| Planowana usługa | Odpowiedzialność | Własne dane | Operacje | Potrzebne informacje od innej usługi |
|---|---|---|---|---|
| Pierwsza — implementowana teraz: **Booking Service** (port 8104) | zapisy na zajęcia, lista rezerwowa, obecność | zapisy: `class_id`, `membership_id`, status, czas zapisu | lista (z filtrami), szczegóły, zapis, rezygnacja, potwierdzenie obecności, lista rezerwowa zajęć | docelowo: limit miejsc i status zajęć (Class Service), ważność karnetu (Membership Service) |
| Druga — istniejąca: **Class Service** (port 8103) | zajęcia grupowe, termin, limit miejsc, status | zajęcia: nazwa, `trainer_id`, termin, limit miejsc, status | lista, szczegóły, utworzenie, odwołanie, zakończenie zajęć | czy trener istnieje i jest aktywny (Trainer Service) |

### 1.6. Granice i właściciele danych
Zapisy zapisuje wyłącznie Booking Service (zmiany zleca członek i recepcja, obecność potwierdza recepcja). Zajęcia i limit miejsc zapisuje wyłącznie Class Service, karnety — wyłącznie Membership Service. Booking Service przechowuje tylko identyfikatory `class_id` i `membership_id`, bez kopii danych innych usług. Podział wynika z odpowiedzialności biznesowej: Class Service odpowiada na pytanie *czy i kiedy odbywają się zajęcia oraz ile mają miejsc*, Membership — *czy członek ma prawo korzystać z klubu*, a Booking — *kto ma miejsce na konkretnych zajęciach, a kto czeka*. Zapisy zmieniają się wiele razy dziennie, grafik zajęć i karnety — rzadko.

### 1.7. Przyszłe wywołanie HTTP (zaplanowane na LAB1, zrealizowane w LAB3 — sekcja „Etap LAB3”)
- nadawca: Booking Service, odbiorca: Class Service,
- kiedy: przy `POST /bookings`, przed zapisem,
- metoda i ścieżka: `GET /classes/{class_id}`, np. `GET /classes/C-001`,
- żądanie: brak body,
- odpowiedź 200:
  ```json
  {"id": "C-001", "name": "Trening obwodowy", "trainer_id": "T-001", "starts_at": "2026-11-20T18:00:00", "ends_at": "2026-11-20T19:00:00", "capacity": 12, "status": "scheduled"}
  ```
- zajęcia `scheduled` -> liczba zapisów `confirmed` mniejsza niż `capacity` i pusta lista rezerwowa -> zapis `confirmed`, w przeciwnym razie `waitlisted`; zajęcia `finished` lub `cancelled` -> 409, zapis nie powstaje,
- Class Service zwraca 404 -> Booking Service zwraca 404 „Class not found”,
- niedostępność odbiorcy (timeout lub błąd połączenia) -> 503, zapis nie powstaje.

Analogicznie Booking Service zapyta Membership Service (`GET /memberships/{membership_id}`), czy karnet jest `active` i nie jest typu `gym_only` (karnet bez zajęć grupowych).

## 2. Model i reguła biznesowa

Model `Booking`:
- `id` — `str`, nadaje serwer w formacie `B-001`, `B-002`, ...,
- `class_id` — `str`, wymagane, format `C-` i co najmniej trzy cyfry (np. `C-001`),
- `membership_id` — `str`, wymagane, format `M-` i co najmniej trzy cyfry (np. `M-001`),
- `status` — nadaje serwer: `confirmed`, `waitlisted`, `cancelled` albo `attended`,
- `created_at` — data i godzina zapisu, nadaje serwer; wyznacza kolejność na liście rezerwowej.

Dane początkowe (wstawiane tylko do pustej bazy):
- `B-001` — zajęcia `C-001`, karnet `M-001`, `confirmed`, 2026-11-15 10:00,
- `B-002` — zajęcia `C-001`, karnet `M-002`, `waitlisted`, 2026-11-15 11:00,
- `B-003` — zajęcia `C-001`, karnet `M-003`, `waitlisted`, 2026-11-15 12:00,
- `B-004` — zajęcia `C-002`, karnet `M-001`, `cancelled`, 2026-11-10 09:00.

**Reguła biznesowa — lista rezerwowa i awans:** gdy członek z potwierdzonym miejscem (`confirmed`) rezygnuje, jego miejsce dostaje pierwsza osoba z listy rezerwowej tych samych zajęć (najwcześniejszy `created_at`). Obie zmiany są wykonywane razem. Nowy zapis na zajęcia, na które ktoś już czeka, trafia na koniec listy rezerwowej — nikt nie może ominąć kolejki.
- dozwolone: `PATCH /bookings/B-001/cancel` -> 200, B-001 `cancelled`, B-002 awansuje na `confirmed`, na liście rezerwowej C-001 zostaje B-003,
- niedozwolone: `PATCH /bookings/B-002/attend` (zapis `waitlisted`, członek nie ma miejsca) -> 409, zapisy bez zmian,
- niedozwolone: `POST /bookings` z `{"class_id": "C-001", "membership_id": "M-002"}` (M-002 ma już aktywny zapis na C-001) -> 409, brak nowego zapisu.

Pozostałe reguły:
- przejścia statusu: `confirmed` -> `cancelled` lub `attended`; `waitlisted` -> `cancelled`; `cancelled` i `attended` są końcowe -> inaczej 409,
- rezygnacja z listy rezerwowej i potwierdzenie obecności nie zwalniają miejsca, więc nikt nie awansuje,
- członek może mieć tylko jeden aktywny zapis (`confirmed` lub `waitlisted`) na te same zajęcia; po rezygnacji może zapisać się ponownie.

Na LAB1 i LAB2 usługa nie znała limitu miejsc zajęć (należy do Class Service), dlatego nowy zapis dostawał `confirmed`, chyba że na zajęcia czekała już lista rezerwowa. Od LAB3 limit pobierany jest z Class Service: `confirmed`, gdy liczba zapisów `confirmed` jest mniejsza niż `capacity` i lista rezerwowa jest pusta, w przeciwnym razie `waitlisted` (sekcja „Etap LAB3”). Wszystkie warunki odrzucenia są sprawdzane w transakcji przed zapisem do bazy.

## 3. Kontrakt API

| Metoda | Ścieżka                         | Znaczenie                                                         | Sukces           | Błędy    |
|--------|---------------------------------|-------------------------------------------------------------------|------------------|----------|
| GET    | `/health`                       | Status i nazwa usługi                                             | 200              | —        |
| GET    | `/bookings`                     | Lista zapisów, opcjonalne filtry `?class_id=` i `?membership_id=` | 200 (także `[]`) | —        |
| GET    | `/bookings/{booking_id}`        | Szczegóły zapisu (nagłówek X-Cache: `HIT` / `MISS` / `BYPASS`)    | 200              | 404      |
| POST   | `/bookings`                     | Zapis na zajęcia                                                  | 201              | 409, 422; od LAB3 także 404, 502, 503 |
| PATCH  | `/bookings/{booking_id}/cancel` | Rezygnacja (z awansem z listy rezerwowej)                         | 200              | 404, 409 |
| PATCH  | `/bookings/{booking_id}/attend` | Potwierdzenie obecności                                           | 200              | 404, 409 |
| GET    | `/classes/{class_id}/waitlist`  | Lista rezerwowa zajęć w kolejności                                | 200 (także `[]`) | —        |

Pola żądań:
- `POST /bookings` — body: `class_id` (`str`, format `C-001`), `membership_id` (`str`, format `M-001`); oba wymagane.
- `PATCH /bookings/{booking_id}/cancel`, `PATCH /bookings/{booking_id}/attend` — bez body.

Odpowiedź sukcesu endpointów domenowych to obiekt `Booking` (lub lista takich obiektów). `GET /classes/{class_id}/waitlist` dla zajęć bez listy rezerwowej zwraca 200 i `[]` — Booking Service nie wie, czy zajęcia o tym `class_id` istnieją (to dane Class Service).

`GET /health` -> 200
```json
{"status": "ok", "service": "booking-service"}
```

`GET /bookings/B-001` -> 200
```json
{"id": "B-001", "class_id": "C-001", "membership_id": "M-001", "status": "confirmed", "created_at": "2026-11-15T10:00:00"}
```

`POST /bookings` z body `{"class_id": "C-003", "membership_id": "M-001"}` -> 201
```json
{"id": "B-005", "class_id": "C-003", "membership_id": "M-001", "status": "confirmed", "created_at": "<data i godzina zapisu>"}
```

`POST /bookings` z body `{"class_id": "C-001", "membership_id": "M-004"}` -> 201, `"status": "waitlisted"` (na C-001 czeka lista rezerwowa).

`PATCH /bookings/B-001/cancel` -> 200
```json
{"id": "B-001", "class_id": "C-001", "membership_id": "M-001", "status": "cancelled", "created_at": "2026-11-15T10:00:00"}
```
a następnie `GET /bookings/B-002` -> 200, `"status": "confirmed"`.

`GET /classes/C-001/waitlist` -> 200 (dane początkowe)
```json
[{"id": "B-002", "class_id": "C-001", "membership_id": "M-002", "status": "waitlisted", "created_at": "2026-11-15T11:00:00"},
 {"id": "B-003", "class_id": "C-001", "membership_id": "M-003", "status": "waitlisted", "created_at": "2026-11-15T12:00:00"}]
```

Błędy:

`GET /bookings/B-999` -> 404
```json
{"detail": "Booking not found"}
```

`POST /bookings` z `{"class_id": "C-001", "membership_id": "M-002"}` -> 409
```json
{"detail": "Member already has an active booking for this class"}
```

`PATCH /bookings/B-002/attend` -> 409
```json
{"detail": "Cannot change booking status from 'waitlisted' to 'attended'"}
```

`PATCH /bookings/B-004/cancel` -> 409
```json
{"detail": "Cannot change booking status from 'cancelled' to 'cancelled'"}
```

`POST /bookings` z `{"class_id": "X-1", "membership_id": "M-001"}` -> 422
```json
{"detail": [{"type": "string_pattern_mismatch", "loc": ["body", "class_id"], "msg": "String should match pattern '^C-\\d{3,}$'", "input": "X-1", "ctx": {"pattern": "^C-\\d{3,}$"}}]}
```

**Format `detail`:** błędy 404 i 409 mają w `detail` tekst. Magazyn zgłasza wyjątki `NotFound` i `Conflict`, a dwa handlery `@app.exception_handler` w `main.py` zamieniają je na odpowiedź JSON, dzięki czemu endpointy nie powtarzają bloków `try/except`. Błędy walidacji Pydantic (422) mają w `detail` listę obiektów z polami `type`, `loc` (miejsce błędu), `msg` (opis) i `input` (odrzucona wartość).

**Dobór kodów:**
- 201 — `POST` utworzył nowy zapis z nowym `id`; 200 — odczyt lub zmiana istniejącego zapisu,
- 404 — zapis o podanym `id` nie istnieje,
- 422 — dane same w sobie są niepoprawne (brak pola, zły format `class_id` lub `membership_id`), niezależnie od stanu magazynu,
- 409 — dane są poprawne, ale kolidują z aktualnym stanem: członek ma już aktywny zapis na te zajęcia, zapis jest w statusie, z którego operacja jest niedozwolona.

## 4. Testy i stan danych

Testy: `tests/test_health.py` (1), `tests/test_bookings.py` (16), `tests/test_persistence_and_cache.py` (10). Fixture `client` z `tests/conftest.py` tworzy dla każdego testu nową bazę w `tmp_path`, pusty `MemoryRedis` i aplikację `create_app(..., now=...)`, więc każdy test zaczyna od danych początkowych B-001–B-004, ma stałą datę zapisu (2026-11-30 12:00) i nie zależy od kolejności uruchomienia.

| Scenariusz                                          | Stan początkowy i dokładne żądanie                                                                                                       | Oczekiwany status, treść i stan                                                                    | Wynik rzeczywisty                                                                                                        | Reset danych             |
|-----------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------|--------------------------|
| Health                                              | świeża aplikacja; `GET /health`                                                                                                          | 200, `{"status": "ok", "service": "booking-service"}`                                              | zgodny — `test_health`                                                                                                   | nowa aplikacja z fixture |
| Lista i szczegóły                                   | dane początkowe; `GET /bookings`, `GET /bookings/B-001`, `GET /bookings?class_id=C-002`                                                  | 200; B-001–B-004; B-001 z pełnymi polami; filtr zwraca tylko B-004                                 | zgodny — `test_list_and_details`, `test_list_can_be_filtered_by_class_and_member`                                        | nowa aplikacja z fixture |
| Zapis -> odczyt                                     | dane początkowe; `POST /bookings` `{"class_id": "C-003", "membership_id": "M-001"}`, potem `GET /bookings/B-005`                         | 201, `B-005`, `confirmed`; GET -> 200, `confirmed`                                                  | zgodny — `test_create_then_read`                                                                                         | nowa aplikacja z fixture |
| Brak zasobu                                         | dane początkowe; `GET /bookings/B-999`, `PATCH /bookings/B-999/cancel`                                                                   | 404, `Booking not found`                                                                           | zgodny — `test_unknown_booking_returns_404`, `test_status_change_of_unknown_booking_returns_404`                         | nowa aplikacja z fixture |
| Błędne dane                                         | dane początkowe; `POST /bookings` z `class_id` `X-1`; bez `membership_id`                                                                | 422 (`loc` = `class_id` / `membership_id`); nadal 4 zapisy                                         | zgodny — `test_invalid_ids_return_422_and_keep_store`                                                                    | nowa aplikacja z fixture |
| Konflikt                                            | dane początkowe; `POST /bookings` `{"class_id": "C-001", "membership_id": "M-002"}`                                                      | 409, `Member already has an active booking for this class`; statusy bez zmian                      | zgodny — `test_duplicate_active_booking_returns_409_and_keeps_store`                                                     | nowa aplikacja z fixture |
| Reguła biznesowa: dozwolona i niedozwolona operacja | dane początkowe; `PATCH /bookings/B-001/cancel`; `PATCH /bookings/B-002/attend`                                                          | 200, B-001 `cancelled`, B-002 `confirmed`, lista rezerwowa C-001 = [B-003]; 409, statusy bez zmian | zgodny — `test_cancel_confirmed_promotes_first_waitlisted`, `test_attend_waitlisted_booking_returns_409_and_keeps_state` | nowa aplikacja z fixture |
| Restart                                             | Uvicorn na porcie 8104, pusta baza, `POST` /bookings C-003/M-001, `PATCH /bookings/B-001/cancel`, Ctrl+C, ponowny start, `GET /bookings` | po restarcie 5 zapisów, B-001 `cancelled`, B-002 `confirmed`                                       | zgodny - dane z `booking.db` (szczegóły w LAB2 "Dowody")                                                                 | usunięcie `booking.db`   |

Pozostałe testy reguł: `test_new_booking_joins_existing_waitlist` (nowy zapis na C-001 trafia na koniec listy rezerwowej), `test_member_can_book_again_after_cancellation`, `test_cancel_waitlisted_does_not_promote_anyone`, `test_cancel_cancelled_booking_returns_409_and_keeps_state`, `test_attend_confirmed_booking` (obecność nie zwalnia miejsca), `test_attended_booking_cannot_be_cancelled`, `test_waitlist_is_ordered_and_empty_list_is_200`.

Wynik testów (`.\.venv\Scripts\python.exe -m pytest -q`): `27 passed` na etapie LAB2; od LAB3 `46 passed` (sekcja „Etap LAB3”).

### Sprawdzenie ręczne przez HTTP

Uvicorn na porcie 8104 bez `--reload`, dane początkowe. GET przez `curl.exe -i`, POST i PATCH przez Swagger UI (`http://localhost:8104/docs`).

| Scenariusz | Żądanie | Oczekiwany wynik | Wynik rzeczywisty                                                                                                                                                                                                                                                                                                                                                                             |
|---|---|---|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Health | `GET /health` | 200, `booking-service` | zgodny: 200, `{"status":"ok","service":"booking-service"}`                                                                                                                                                                                                                                                                                                                                    |
| Brak zasobu | `GET /bookings/B-999` | 404, `Booking not found` | zgodny: 404, `{"detail":"Booking not found"}`                                                                                                                                                                                                                                                                                                                                                 |
| Błędne dane | `POST /bookings` `{"class_id": "X-1", "membership_id": "M-001"}` | 422, `loc` = `["body", "class_id"]` | zgodny: 422, `"loc": ["body", "class_id"]`                                                                                                                                                                                                                                                                                                                                                    |
| Konflikt | `POST /bookings` `{"class_id": "C-001", "membership_id": "M-002"}` | 409, `Member already has an active booking for this class` | zgodny: 409, `"detail": "Member already has an active booking for this class"`                                                                                                                                                                                                                                                                                                                |
| Zapis -> odczyt | `POST /bookings` `{"class_id": "C-003", "membership_id": "M-001"}`, potem `GET /bookings/B-005` | 201, `B-005`, `confirmed`; GET -> 200 | zgodny: 201, `B-005`; GET -> 200, `"status":"confirmed"`                                                                                                                                                                                                                                                                                                                                       |
| Kolejka | `POST /bookings` `{"class_id": "C-001", "membership_id": "M-004"}`, potem `GET /classes/C-001/waitlist` | 201, `B-006`, `waitlisted`; lista: B-002, B-003, B-006 | zgodny: 201, `B-006`, `"status":"waitlisted"`; lista rezerwowa C-001: B-002, B-003, B-006                                                                                                                                                                                                                                                                                                     |
| Reguła: niedozwolone | `PATCH /bookings/B-002/attend` | 409, `Cannot change booking status from 'waitlisted' to 'attended'` | zgodny: 409, `"detail": "Cannot change booking status from 'waitlisted' to 'attended'"`                                                                                                                                                                                                                                                                                                       |
| Reguła: status końcowy | `PATCH /bookings/B-001/attend`, potem `PATCH /bookings/B-001/cancel` | 200 `attended`; 409, zapis bez zmian | zgodny: 200 `attended`; 409, `"detail": "Cannot change booking status from 'attended' to 'cancelled'"` (obecność jest statusem końcowym)                                                                                                                                                                                                                                                      |
| Reguła: awans | `PATCH /bookings/B-001/cancel`, potem `GET /bookings/B-002`, `GET /classes/C-001/waitlist` | 200, B-001 `cancelled`; B-002 `confirmed`; lista: B-003 | zgodny: 200, B-001 `"status": "cancelled"`; GET B-002 -> `"status":"confirmed"`; lista rezerwowa C-001: B-003 |

Wiersze od „Health” do „Reguła: status końcowy” wykonano w jednym uruchomieniu serwera. Ponieważ „Reguła: status końcowy” zmieniła B-001 na `attended` (status końcowy), serwer uruchomiono ponownie i „Reguła: awans” wykonano na danych początkowych (stąd na liście rezerwowej został tylko B-003).

**Eksperyment z restartem:** uruchomiono `.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8104` (bez `--reload`) i wykonano `PATCH /bookings/B-001/cancel` (wiersz „Reguła: awans”) — B-001 zmienił się na `cancelled`, a B-002 awansował z listy rezerwowej na `confirmed`. `Invoke-RestMethod http://localhost:8104/bookings` przed restartem zwrócił: B-001 `cancelled`, B-002 `confirmed`, B-003 `waitlisted`, B-004 `cancelled`. Po `Ctrl+C` i ponownym uruchomieniu tym samym poleceniem ten sam odczyt zwrócił dane początkowe: B-001 `confirmed`, B-002 `waitlisted`, B-003 `waitlisted`, B-004 `cancelled` — zmiany zniknęły.

Dane przetrwały między żądaniami, bo magazyn to słownik Pythona w obiekcie `BookingStore`, tworzony raz w `create_app()` i trzymany w pamięci działającego procesu Uvicorna (`app.state.store`). Po zatrzymaniu procesu pamięć jest zwalniana, a przy nowym starcie `create_app()` tworzy magazyn od nowa z danymi początkowymi.

## 5. Porównanie architektur

Monolit:
```
Klient
  |
  v
+-------------------------------------------------+
| Aplikacja klubu (1 proces)                      |
|  karnety, trenerzy, zajęcia, zapisy             |
|  limit miejsc = wywołanie funkcji, JOIN w bazie |
+-------------------------------------------------+
  |
  v
Jedna baza danych
```

Modularny monolit:
```
Klient
  |
  v
+-----------------------------------------------+
| Aplikacja klubu (1 proces)                    |
|  [Membership]  [Trainer]  [Class]  [Booking]  |
|        ^                      ^        |      |
|        +---- wywołania w kodzie -------+      |
+-----------------------------------------------+
  |
  v
Jedna baza (tabele logicznie przypisane do modułów)
```

Mikrousługi:
```
Klient
  |
  v
API Gateway (planowany)
  |
  +--> Membership Service (8101) --> karnety
  +--> Trainer Service    (8102) --> trenerzy, dostępność, treningi personalne
  +--> Class Service      (8103) --> zajęcia grupowe, limity miejsc
  +--> Booking Service    (8104) --> zapisy, lista rezerwowa
             |
             +-- HTTP (planowane): GET /classes/{id} -------> Class Service
             +-- HTTP (planowane): GET /memberships/{id} ---> Membership Service
```

1. **Dlaczego twoja usługa może być mikrousługą i czym różni się od klasy/modułu?** Ma spójną odpowiedzialność (kto ma miejsce na zajęciach, a kto czeka), własne dane i własne reguły (awans z listy rezerwowej, jeden aktywny zapis), działa jako osobny proces na porcie 8104 i udostępnia API HTTP. Zapisy zmieniają się znacznie częściej niż grafik zajęć — przy popularnych zajęciach jest to najbardziej obciążona część systemu, którą warto móc wdrażać i skalować niezależnie. Moduł działałby w tym samym procesie i odczytywał limit miejsc wywołaniem funkcji.
2. **Jak wyglądałby system jako monolit?** Jedna aplikacja i jedna baza; tabela zapisów miałaby klucz obcy do tabeli zajęć, a decyzja „miejsce czy lista rezerwowa” byłaby jednym zapytaniem z `COUNT` zapisów i `JOIN` z limitem miejsc, w jednej transakcji.
3. **Co zmieni podział na usługi, w tym koszty sieci i wpływ awarii zależności?** Booking Service nie może zrobić `JOIN` z zajęciami — limit miejsc pobierze przez sieć z Class Service. Dochodzą opóźnienia, timeouty i decyzja, co zrobić przy niedostępności Class Service (odmówić z 503 zamiast zapisywać bez sprawdzenia limitu). Zapis i zmiana limitu w Class Service nie są jedną transakcją. Awaria Booking Service nie wyłącza grafiku zajęć ani karnetów, ale blokuje nowe zapisy.
4. **Którą architekturę wybrałbyś dla obecnej skali problemu i dlaczego?** Dla jednego klubu wystarczyłby modularny monolit — mniej infrastruktury i jedna transakcja dla zapisu i limitu. Mikrousługi byłyby uzasadnione przy sieci klubów i masowych zapisach na popularne zajęcia; w projekcie stosujemy je, bo są celem przedmiotu.

## 6. Dokumentacja wykorzystana podczas pracy

| Odnośnik do fragmentu | Rozwiązywany problem | Co zastosowano w kodzie | Jak sprawdzono działanie |
|---|---|---|---|
| [FastAPI — Query Parameters: Optional parameters](https://fastapi.tiangolo.com/tutorial/query-params/#optional-parameters) | filtrowanie listy zapisów po zajęciach i karnecie bez osobnych endpointów | `class_id: str \| None = None`, `membership_id: str \| None = None` w `GET /bookings` | `test_list_can_be_filtered_by_class_and_member`; ręcznie `curl.exe http://localhost:8104/bookings?class_id=C-002` |
| [FastAPI — Handling Errors: Install custom exception handlers](https://fastapi.tiangolo.com/tutorial/handling-errors/#install-custom-exception-handlers) | jednolita zamiana wyjątków domenowych na 404 i 409 bez powtarzania `try/except` w każdym endpoincie | `@app.exception_handler(NotFound)` -> 404 i `@app.exception_handler(Conflict)` -> 409 w `main.py`; magazyn zgłasza wyjątki domenowe | `test_unknown_booking_returns_404`, `test_duplicate_active_booking_returns_409_and_keeps_store`; ręcznie w `/docs` (tabela „Sprawdzenie ręczne”) |
| [Pydantic — Fields: String constraints](https://docs.pydantic.dev/latest/concepts/fields/#string-constraints) | odrzucenie identyfikatorów w złym formacie przed wejściem do magazynu | `Field(pattern=r"^C-\d{3,}$")` dla `class_id`, `Field(pattern=r"^M-\d{3,}$")` dla `membership_id` w `BookingCreate` | `test_invalid_ids_return_422_and_keep_store`; ręcznie `{"class_id": "X-1", ...}` -> 422 |

## 7. Ograniczenia, autorzy i AI

- (stan LAB1–LAB2) usługa nie znała limitu miejsc zajęć i nie sprawdzała zajęć ani karnetu — od LAB3 robi to przez Class Service i Membership Service (sekcja „Etap LAB3”),
- potwierdzenie obecności nie sprawdza, czy zajęcia już się odbyły, a rezygnacja nie ma limitu czasu przed zajęciami,
- dwa równoległe zapisy tego samego członka zatrzyma indeks częściowy w bazie, ale dwa równoległe zapisy różnych osób mogą oba trafić na pustą listę rezerwową,
- create_all nie zmienia istniejących tabel, zmiana schematu wymaga usunięcia booking.db albo migracji,

Autorzy i wkład: 
- Julia - Booking Service na etapie LAB1: projekt domeny i reguły listy rezerwowej, model, magazyn w pamięci, endpointy, testy, sprawdzenie ręczne i README.
- AI: Claude (Anthropic) - szkic kodu, testów i README na wzór pozostałych usług projektu. Weryfikacja: `pytest -q`, ręczne sprawdzenie endpointów i kodów 404/409/422 w `/docs` i przez `curl.exe`, eksperyment z restartem, przeczytanie i omówienie każdego fragmentu kodu.

# Uzupełnienie README — LAB2
 
## Zmiany i decyzje
 
- **Co zachowano z LAB1:** domenę i granice (sekcje 1–7), kontrakt API, regułę listy rezerwowej i awansu, przejścia statusów, `create_app()`, zegar `now` i testy `test_bookings.py`.
- **Co zmieniono i dlaczego:** słownik w pamięci zastąpiono bazą SQLite (SQLAlchemy 2.0), żeby zapisy i kolejność listy rezerwowej przetrwały restart. Moduły: `models.py` (Pydantic), `db_models.py` (tabela), `database.py` (silnik i sesje), `repository.py` (operacje w transakcjach), `cache.py` (Redis), `main.py` (`lifespan` i endpointy).
- **Właściciel danych oraz granice drugiej usługi:** tabelę `bookings` zapisuje wyłącznie Booking Service. Zajęcia i ich limit miejsc należą do Class Service, karnety do Membership Service — Booking przechowuje tylko ich identyfikatory (`class_id`, `membership_id`), bez kluczy obcych, i nie czyta ich baz. Sprawdzenie zajęć i karnetu przez HTTP to kolejny etap (LAB3, sekcja 1.7).
- **Model tabel, klucze, powiązania i ograniczenia:**
  | Tabela | Kolumny | Klucze i ograniczenia |
  |---|---|---|
  | `bookings` | `id`, `class_id`, `membership_id`, `status`, `created_at` | PK `id`; indeksy `class_id` i `membership_id`; `CHECK status IN ('confirmed','waitlisted','cancelled','attended')`; **unikalny indeks częściowy** `(class_id, membership_id) WHERE status IN ('confirmed','waitlisted')` |
  Indeks częściowy sprawia, że regułę „jeden aktywny zapis członka na te same zajęcia” pilnuje także baza — nawet gdy dwa równoległe żądania miną sprawdzenie w kodzie, drugi zapis zostanie odrzucony. Zapisy `cancelled` i `attended` nie są nim objęte, więc po rezygnacji można zapisać się ponownie. Na `409` zamieniane jest tylko naruszenie unikalności (`_unique_guard` w `repository.py`: indeks częściowy -> „Member already has an active booking for this class”, klucz główny -> „Booking with this id already exists”); inne błędy bazy, np. `CHECK`, nie są maskowane jako konflikt.
- **Zachowana reguła biznesowa, operacja dozwolona i odrzucona:** lista rezerwowa i awans. Dozwolone: `PATCH /bookings/B-001/cancel` -> 200, B-001 `cancelled`, B-002 awansuje na `confirmed`. Odrzucone: `PATCH /bookings/B-003/attend` (zapis `waitlisted`) -> 409 `Cannot change booking status from 'waitlisted' to 'attended'`; `POST /bookings` C-001/M-002 -> 409 `Member already has an active booking for this class`. Rezygnacja i awans to dwie zmiany w jednej transakcji `with sessions.begin()` — albo zapiszą się obie, albo żadna.
- **Odczyt objęty cache, uzasadnienie, dopuszczalna nieaktualność:** `GET /bookings/{booking_id}` — członek i recepcja często sprawdzają „czy mam miejsce”, a pojedynczy zapis zmienia się rzadko (rezygnacja, obecność, awans). Lista zapisów, filtry i lista rezerwowa nie są cache'owane: zmieniają się przy każdym zapisie i to na nich opiera się reguła kolejki, więc zawsze są czytane z bazy. Przy udanym unieważnieniu nieaktualność nie występuje; po nieudanym `DEL` stary status zapisu może być widoczny do końca TTL (60 s) — dopuszczalne dla podglądu, bo decyzje (awans, duplikat, przejścia) zapadają w bazie.
- **Prefiks, klucz, TTL, unieważnianie po zapisie:** klucz `{CACHE_PREFIX}:booking:{id}`, np. `lab2:fitness-club:booking-service:booking:B-001`; TTL 60 s (`CACHE_TTL_SECONDS`). Po udanym `cancel` unieważniane są **dwa** klucze: odwołanego zapisu i zapisu, który awansował z listy rezerwowej (inaczej awansowana osoba widziałaby w cache nadal `waitlisted`). Po `attend` — klucz tego zapisu. Kolejność: najpierw commit w bazie, potem `DEL`. `POST /bookings` nie unieważnia cache (nowe `id`), a 404 nie trafia do cache. Adapter: timeout 0,3 s bez ponowień; błąd `GET`/`SET` -> odpowiedź z bazy z `X-Cache: BYPASS`; błąd `DEL` -> zmiana w bazie zostaje, w logu `Invalidation failed; old value may survive until TTL`.
## Uruchomienie
 
Wymagania: Python 3.12+, PowerShell, Docker Desktop (Redis 7, tylko do ręcznych scenariuszy). Testy nie wymagają Redis ani Dockera. Bez sekretów — wszystkie adresy są lokalne.
 
```powershell
cd booking-service
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
 
docker run --name lab2-redis -p 127.0.0.1:6379:6379 -d redis:7-alpine   # później: docker start lab2-redis
docker exec lab2-redis redis-cli ping                                    # PONG
 
$env:CACHE_PREFIX = 'lab2:fitness-club:booking-service'
$env:CACHE_TTL_SECONDS = '60'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8104
```
 
| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./booking.db` | baza w pliku `booking.db` w katalogu uruchomienia |
| `REDIS_URL` | `redis://localhost:6379/0` | adres Redis |
| `CACHE_PREFIX` | `lab2:fitness-club:booking-service` | prefiks kluczy (inny niż w pozostałych usługach) |
| `CACHE_TTL_SECONDS` | `60` | czas życia wpisu w cache |
 
Port API: 8104. Schemat tworzy `Base.metadata.create_all()` w `lifespan` przy starcie (razem z indeksem częściowym); dane początkowe są wstawiane tylko do pustej bazy. Reset danych: zatrzymać Uvicorna i usunąć `booking.db`; reset cache: `docker exec lab2-redis redis-cli DEL <klucz>`. Zmiana zmiennych wymaga ponownego uruchomienia Uvicorna.
 
## Dowody
 
Scenariusze z rzeczywistym Redis wykonano ręcznie: Redis 7 w Dockerze (`lab2-redis`), usługa na 8104 na świeżej bazie, żądania HTTP przez `Invoke-WebRequest`, `TTL` i `EXISTS` przez `docker exec lab2-redis redis-cli`. Awarię Redis symuluje `docker stop lab2-redis`, a odłączenie klienta — restart usługi z `REDIS_URL=redis://127.0.0.1:9999/0`. Dokładne żądania są w kolumnie „Stan początkowy i żądanie”.
 
| Scenariusz | Stan początkowy i żądanie | Oczekiwany wynik | Wynik rzeczywisty | Reset |
|---|---|---|---|---|
| Zapis i odczyt po restarcie bez cache | pusta baza; start z `REDIS_URL=redis://127.0.0.1:9999/0`; `POST /bookings` C-003/M-001, `PATCH /bookings/B-001/cancel`, `Ctrl+C`, ponowny start, `GET /bookings`, `GET /classes/C-001/waitlist` | po restarcie B-005 istnieje, B-001 `cancelled`, B-002 `confirmed` (awans przetrwał), na liście rezerwowej C-001 tylko B-003 | zgodny: 201 `B-005` `confirmed`; 200 B-001 `cancelled`; po restarcie 5 zapisów, B-002 `confirmed`, lista rezerwowa C-001 = [B-003]; odczyt B-001 z `x-cache: BYPASS` | usunięcie `booking.db` |
| Reguła: sukces i odrzucenie bez zmiany | dane początkowe; `PATCH /bookings/B-001/cancel`; `PATCH /bookings/B-003/attend`; `POST /bookings` C-001/M-002; `POST` z `class_id` `X-1` | 200 + awans B-002; 409; 409; 422; po odrzuceniach brak zmian | zgodny: 200; 409 `Cannot change booking status from 'waitlisted' to 'attended'`; 409 `Member already has an active booking for this class`; 422 `string_pattern_mismatch` dla `class_id`; lista zapisów bez nowych pozycji | usunięcie `booking.db` |
| MISS -> HIT, liczba odczytów bazy | pusty cache; 2× `GET /bookings/B-001`; `redis-cli TTL $key` | MISS, HIT, ta sama treść; TTL ≤ 60; baza czytana raz | zgodny: 200 `MISS`, 200 `HIT`, ta sama treść (B-001 `confirmed`); `TTL` = 60. Liczbę odczytów bazy potwierdza test `test_miss_then_hit_reads_database_once` | `redis-cli DEL $key` |
| Wygaśnięcie TTL | B-001 w cache; odczekanie 65 s; `TTL $key`; GET | TTL = -2; GET -> MISS | zgodny: po 65 s `TTL` = -2; GET → 200 `MISS` | samoczynnie |
| Zmiana i unieważnienie | B-002 `waitlisted` w cache (MISS, HIT); `PATCH /bookings/B-001/cancel`; `EXISTS` dla B-001 i B-002; `GET /bookings/B-002` | 200; EXISTS B-001 = 0 i B-002 = 0; GET B-002 -> MISS, `confirmed` | zgodny: B-002 `MISS`, `HIT` (`waitlisted`); PATCH → 200 B-001 `cancelled`; `EXISTS` B-001 = 0, B-002 = 0; GET B-002 → 200 `MISS`, `confirmed` | usunięcie `booking.db` |
| Awaria GET, SET, DELETE cache | `docker stop lab2-redis`; `GET /bookings/B-003`; `POST /bookings` C-003/M-002; `docker start lab2-redis`; GET; potem (krok 5) `PATCH /bookings/B-002/cancel` przy odłączonym Redis | GET -> 200 `BYPASS`; POST -> 201; zapisy działają; ostrzeżenia w logu; brak 500 | zgodny: GET B-003 → 200 `BYPASS`; POST → 201 `B-005` `confirmed`; po `docker start` GET B-003 → 200 `MISS`; PATCH B-002 bez Redis → 200 `cancelled`; w logu `Cache unavailable; reading database` i `Invalidation failed; old value may survive until TTL`; brak 500. Awarię samego `SET` sprawdza test `test_cache_set_failure_returns_database_value_as_bypass` | `docker start lab2-redis` |
| Przywrócenie Redis, możliwa stara wartość | TTL 300; `GET /bookings/B-003` (`waitlisted` w cache); restart z `REDIS_URL` na port 9999; `PATCH /bookings/B-002/cancel` (B-003 awansuje w bazie, `DEL` nieudany); restart z poprawnym adresem; GET B-003; `TTL`; `DEL`; GET | po przywróceniu HIT ze starym `waitlisted` (w bazie `confirmed`) aż do `DEL` lub końca TTL; po `DEL` -> MISS, `confirmed` | zgodny: GET B-003 → `MISS` `waitlisted`, `TTL` = 300; PATCH B-002 → 200 (B-003 awansuje w bazie, `DEL` nieudany); po przywróceniu GET B-003 → `HIT` ze starym `waitlisted`, `TTL` = 292; `DEL` = 1; GET → `MISS`, `confirmed` | `redis-cli DEL $key` |
 
**Testy automatyczne** (zamiennik `MemoryRedis`, baza w `tmp_path`, bez Dockera) — `.\.venv\Scripts\python.exe -m pytest -q`: `27 passed`.
 
Własne testy LAB2 (`tests/test_persistence_and_cache.py`):
 
| Test | Co wykazuje |
|---|---|
| `test_changes_survive_new_app_instance` | **trwałość:** nowy zapis, rezygnacja i awans z listy rezerwowej widoczne w drugiej instancji na tym samym pliku bazy, z pustym cache (`MISS`); `seed()` nie dubluje danych |
| `test_miss_then_hit_reads_database_once` | **HIT/MISS:** `MISS`, potem `HIT` z tą samą treścią; repozytorium wywołane raz; TTL = 60 |
| `test_cancel_invalidates_cancelled_and_promoted_booking` | **unieważnienie:** po rezygnacji znikają klucze odwołanego i awansowanego zapisu; GET awansowanego -> `MISS`, `confirmed` |
| `test_redis_outage_does_not_block_read_or_write` | **awaria cache:** GET -> `BYPASS`, rezygnacja i nowy zapis działają; po powrocie Redis dane aktualne |
| `test_attend_invalidates_cache` | po `attend` następny GET -> `MISS`, `attended` |
| `test_cache_set_failure_returns_database_value_as_bypass` | awaria samego `SET`: odpowiedź z bazy, `BYPASS`, brak wpisu w cache |
| `test_failed_invalidation_can_leave_stale_value` | ograniczenie: po nieudanym `DEL` cache zwraca stary status awansowanego zapisu |
| `test_missing_booking_is_not_cached` | 404 nie trafia do cache |
| `test_rejected_operation_rolls_back` | odrzucona rezygnacja (409) nie zmienia bazy |
| `test_database_rejects_second_active_booking` | indeks częściowy odrzuca drugi aktywny zapis tego samego członka na te zajęcia także z pominięciem repozytorium; zapis `cancelled` nie jest blokowany |
 
Testy automatyczne nie łączą się z Redis - scenariusze z rzeczywistym Redis są tylko w tabeli powyżej.
 
## Porównanie i ograniczenia
 
| Cecha | Pamięć procesu (LAB1) | SQLite (LAB2) | Redis jako cache (LAB2) |
|---|---|---|---|
| Rola | stan procesu | trwałe źródło prawdy, kolejność listy rezerwowej | odtwarzalna kopia `GET /bookings/{id}` |
| Restart Uvicorna | zmiany znikają | `booking.db` zostaje | osobny proces, wpis żyje do końca TTL |
| Brak danych | stan utracony | brak rekordu -> 404 | MISS — normalna sytuacja |
| Trudność | utrata zmian | schemat, transakcje, indeks częściowy | aktualność, dwa klucze przy awansie, awarie |
 
1. **Co zmieniło się dla klienta API, a co wewnątrz usługi?** Dla klienta tylko nagłówek `X-Cache` w `GET /bookings/{id}` i to, że zapisy przetrwają restart. Wewnątrz: SQLite przez SQLAlchemy, repozytorium z transakcjami zamiast słownika, cache-aside w Redis i `lifespan` przygotowujący bazę oraz klienta Redis.
2. **Dlaczego baza i cache nie zmieniają automatycznie aplikacji w system mikroserwisowy?** To nadal jeden proces z jedną odpowiedzialnością. O mikrousługach decydują granice odpowiedzialności, własność danych i komunikacja przez sieć między usługami.
3. **Czy druga usługa powinna pisać do tych samych tabel?** Nie. Class Service nie może sam dopisywać ani awansować zapisów — ominąłby regułę kolejki. Jeśli będzie potrzebował listy uczestników, zapyta przez API.
4. **Skutki awarii:** awaria procesu — usługa niedostępna, dane bezpieczne w `booking.db`; awaria Redis — odczyty z bazy (`BYPASS`), zapisy działają, możliwy stary status do końca TTL po nieudanym `DEL`; awaria bazy — zapisy i odczyty spoza cache kończą się błędem.
5. **Jakie opóźnienie aktualizacji dopuszcza odbiorca?** Członek sprawdzający swój zapis — do 60 s w razie awarii Redis. Rezygnacja, awans i nowe zapisy nie dopuszczają żadnego opóźnienia, dlatego lista rezerwowa i sprawdzanie duplikatów zawsze czytają bazę.
6. **Co wymaga sprawdzenia przy zmianie SQLite na PostgreSQL?** Sterownik, `DATABASE_URL` poza repozytorium, migracje (Alembic zamiast `create_all`), indeks częściowy (`postgresql_where` zamiast `sqlite_where`), inny komunikat błędu unikalności (warunki w `_unique_guard`), blokady wierszy przy awansie (`SELECT ... FOR UPDATE`) i ponowne uruchomienie testów.
Ograniczenia:
- **Nieudane unieważnianie:** commit w bazie i `DEL` w Redis nie są jedną transakcją — po nieudanym `DEL` stary status (np. `waitlisted` awansowanej osoby) może być widoczny do końca TTL.
- **Współbieżność:** dwa równoległe zapisy tego samego członka zatrzyma indeks częściowy, ale dwa równoległe zapisy różnych osób mogą oba trafić na pustą listę rezerwową; nadawanie kolejnego `id` też nie jest chronione (drugi zapis dostanie 409 z unikalności klucza).
- **Zmiany schematu:** `create_all` nie zmienia istniejących tabel — zmiana modelu wymaga usunięcia `booking.db` albo migracji.
- **Limit miejsc i ważność karnetu** na etapie LAB2 nie były sprawdzane — dodano w LAB3 (zapytania do Class i Membership Service).
- **Czy cache jest właściwy dla odbiorcy:** tak dla podglądu pojedynczego zapisu; nie dla listy rezerwowej, dlatego nie jest cache'owana.
## Dokumentacja i autorzy
 
| Źródło | Problem | Zastosowanie | Weryfikacja |
|---|---|---|---|
| [SQLAlchemy — Session Basics: Framing out a begin / commit / rollback block](https://docs.sqlalchemy.org/en/20/orm/session_basics.html#framing-out-a-begin-commit-rollback-block) | rezygnacja i awans z listy rezerwowej muszą zapisać się razem albo wcale | `with self.sessions.begin() as db:` w `cancel_booking` (obie zmiany w jednej transakcji) i w pozostałych zapisach | `test_changes_survive_new_app_instance` (awans przetrwał restart), `test_rejected_operation_rolls_back` |
| [SQLAlchemy — SQLite dialect: Partial Indexes](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#partial-indexes) | reguła „jeden aktywny zapis” chroniona tylko w kodzie przepuszcza równoległe żądania | `Index(..., unique=True, sqlite_where=text("status IN ('confirmed', 'waitlisted')"))` w `db_models.py` i mapowanie błędu w `_unique_guard` | `test_database_rejects_second_active_booking`; ręcznie: 409 przy drugim zapisie C-001/M-002 |
 
- **Wkład:** Dominik - cały etap LAB2 (sekcja 7 zawiera podział całej usługi).
- **AI:** Claude (Anthropic) - szkic kodu i testów LAB2; `database.py` i `cache.py` z paczki LAB2 bez zmian. Weryfikacja: `pytest -q` (`27 passed`), uruchomienie usługi z restartem, scenariusze z Redis.
- **Kolejny etap:** LAB3 — rejestracja w Eurece jako `BOOKING-SERVICE` (8104); przy `POST /bookings` odnajdywanie `CLASS-SERVICE` (zajęcia `scheduled`, limit miejsc decyduje `confirmed`/`waitlisted`) i `MEMBERSHIP-SERVICE` (karnet aktywny, nie `gym_only`) po nazwie logicznej, z mapowaniem 404/409/502/503.

# Etap LAB3 — rejestracja w Eurece i wywołania Class Service oraz Membership Service

Wspólna dokumentacja LAB3 całego systemu (wszystkie usługi, uruchomienie z Eureką i `start.ps1`, kontrakty, wyniki scenariuszy ręcznych, ograniczenia, źródła) jest w głównym [README](../README.md). Poniżej tylko zmiany w tej usłudze.

## Zmiany w Booking Service

- **Rejestracja:** usługa rejestruje się w Eurece jako `BOOKING-SERVICE` na porcie 8104 (`app/eureka.py`, zmienne `EUREKA_SERVER_URL`, `SERVICE_NAME`, `SERVICE_PORT`, `INSTANCE_IP`, `INSTANCE_HOST`; zależność `py-eureka-client==0.13.3`).
- **Cykl życia:** `create_app(database_url=None, redis_client=None, now=None, eureka_client=None)`. Dotychczasowy `lifespan` z LAB2 nazywa się `storage_lifespan`; nowy `lifespan`: baza i Redis -> `eureka_client.start()` -> obsługa żądań -> `eureka_client.stop()` -> zamknięcie Redis i bazy.
- **Sprawdzenie przed zapisem:** `POST /bookings` po walidacji Pydantic pobiera najpierw `GET /classes/{class_id}` z `CLASS-SERVICE`, potem `GET /memberships/{membership_id}` z `MEMBERSHIP-SERVICE` (`app/eligibility.py`, `do_service`, timeout 3 s). Gdy zajęcia odrzucą zapis, karnet nie jest już sprawdzany. Endpoint jest `async def`, a zapis SQLAlchemy wykonuje się przez `run_in_threadpool`.
- **Limit miejsc:** `capacity` z odpowiedzi Class Service trafia do `BookingRepository.create_booking(payload, capacity)`. Zapis dostaje `confirmed`, gdy liczba zapisów `confirmed` na te zajęcia jest mniejsza niż limit i lista rezerwowa jest pusta, w przeciwnym razie `waitlisted`. Awans z listy rezerwowej po rezygnacji działa bez zmian (LAB1–LAB2).

| Sytuacja | Odpowiedź `POST /bookings` |
|---|---|
| zajęcia `scheduled`, karnet `active`, typ i termin pasują | reguła duplikatu, potem 201 `confirmed` albo `waitlisted` |
| zajęcia nie istnieją / karnet nie istnieje | 404 `Class not found` / `Membership not found` |
| zajęcia `finished` lub `cancelled` | 409 `Class is not open for booking (status '...')` |
| karnet nie jest `active` | 409 `Membership is not active (status '...')` |
| karnet `gym_only` (bez zajęć grupowych) | 409 `Membership type 'gym_only' does not include group classes` |
| data zajęć poza okresem ważności karnetu | 409 `Membership is not valid on the class date` |
| karnet `morning`, zajęcia zaczynają się o 12:00 lub później | 409 `Membership type 'morning' allows only classes starting before 12:00` |
| inny błąd HTTP / odpowiedź bez wymaganych pól | 502 `Class Service returned an HTTP error` / `Class Service returned an invalid response` (analogicznie Membership) |
| brak instancji, brak połączenia, timeout | 503 `Class Service is unavailable` / `Membership Service is unavailable` |

Przy każdym błędzie zależności zapis nie powstaje. Pozostałe endpointy, baza, cache i reguły z LAB1–LAB2 bez zmian.

## Uruchomienie z Eureką

```powershell
$env:EUREKA_SERVER_URL = 'http://127.0.0.1:8761'
$env:SERVICE_NAME = 'BOOKING-SERVICE'
$env:SERVICE_PORT = '8104'
$env:CACHE_PREFIX = 'lab2:fitness-club:booking-service'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8104
```

`SERVICE_PORT` musi być równy `--port`; usługę uruchamiamy we własnym terminalu. Do zapisu potrzebne są działające Class Service i Membership Service (a Class Service przy tworzeniu zajęć — Trainer Service). Całość uruchamia `start.ps1` w katalogu głównym.

## Testy LAB3

Wynik `.\.venv\Scripts\python.exe -m pytest -q`: `46 passed` (27 testów LAB1–LAB2 + 19 testów LAB3). Testy nie łączą się z Eureką — `tests/conftest.py` wstrzykuje atrapę `FakeEurekaClient` (`start`, `stop`, `do_service`), która odpowiada jak Class Service i Membership Service na danych testowych (m.in. zajęcia z limitem 1 miejsca, odwołane zajęcia, karnety `morning`, `gym_only`, zawieszony i wygasły przed datą zajęć). Plik testów LAB2 ma teraz nazwę `tests/test_persistence_and_cache.py` (poprawiona literówka).

| Test | Co wykazuje |
|---|---|
| `test_eureka_lifecycle.py::test_eureka_client_starts_and_stops_with_the_app` | klient Eureki startuje i zatrzymuje się razem z aplikacją |
| `test_booking_checks_class_and_membership_by_logical_names` | 201; wywołania `("CLASS-SERVICE", "/classes/C-003", "json", 3)` i `("MEMBERSHIP-SERVICE", "/memberships/M-001", "json", 3)` w tej kolejności |
| `test_full_class_puts_member_on_waitlist` | zajęcia z limitem 1: pierwszy zapis `confirmed`, drugi `waitlisted` |
| `test_unknown_class_returns_404_without_asking_membership` | 404 `Class not found`; Membership Service nie jest pytany |
| `test_class_not_scheduled_returns_409` | odwołane zajęcia → 409 |
| `test_class_service_unavailable_returns_503` (`URLError`, `TimeoutError`) | 503, `/health` nadal 200, brak nowego zapisu |
| `test_class_service_http_error_returns_502`, `test_invalid_class_response_returns_502` | błąd 500 lub zła odpowiedź Class Service → 502 |
| `test_unknown_membership_returns_404` | 404 `Membership not found` |
| `test_membership_rules_return_409` (zawieszony, `gym_only`, wygasły przed datą zajęć) | 409 z odpowiednim komunikatem, brak nowego zapisu |
| `test_morning_membership_only_for_classes_before_noon` | `morning`: zajęcia o 9:00 → 201, o 18:00 → 409 |
| `test_membership_service_unavailable_returns_503` (`URLError`, `TimeoutError`) | 503, `/health` nadal 200 |
| `test_membership_service_http_error_returns_502` | błąd 500 Membership Service → 502 |
| `test_invalid_ids_are_rejected_without_calling_other_services` | 422 bez żadnego wywołania przez Eurekę |
| `test_remote_checks_do_not_bypass_local_duplicate_rule` | zajęcia i karnet poprawne, ale członek ma aktywny zapis → 409 reguły lokalnej |

Testy LAB1–LAB2 dostają w fixture `client` atrapę Eureki; dane atrapy są dobrane tak, żeby zachowały dotychczasowe scenariusze (np. C-002 jest w atrapie `scheduled`, choć w danych startowych Class Service jest odwołane).

Wyniki ręcznych scenariuszy z prawdziwą Eureką i pozostałymi usługami (rejestracja, 201 `confirmed`, pełne zajęcia → `waitlisted`, awans, 404, 409 dla zajęć i karnetów, 503 przy zatrzymanym Class lub Membership Service i powrót do 201 po ok. 35–39 s) — tabela „Przepływ Booking -> Class i Booking -> Membership” w głównym [README](../README.md).

## Ograniczenia LAB3

- sprawdzenie zajęć i karnetu oraz zapis nie są atomowe — między odpowiedziami innych usług a zapisem zajęcia mogą zostać odwołane, a karnet zawieszony,
- limit miejsc jest liczony we własnej bazie w chwili zapisu; dwa równoczesne zapisy na ostatnie miejsce mogą oba dostać `confirmed`, a zmniejszenie `capacity` w Class Service nie przesuwa istniejących zapisów na listę rezerwową,
- odpowiedzi `GET /classes/{id}` i `GET /memberships/{id}` mogą pochodzić z cache Redis usług docelowych — po nieudanym unieważnieniu przez TTL (60 s) możliwy stary status,
- dane startowe z LAB1 mają na C-001 dwie osoby na liście rezerwowej, choć zajęcia mają 12 miejsc (powstały, zanim usługa znała limit); przez regułę „nie omijaj kolejki” każdy nowy zapis na C-001 trafia na listę rezerwową — limit miejsc pokazano na nowych zajęciach C-003 z limitem 1,
- po ponownym uruchomieniu usługi docelowej pierwsze żądania mogą jeszcze dawać 503, dopóki Booking Service nie odświeży kopii rejestru (w próbach ok. 35–39 s),
- jedna próba wywołania z timeoutem 3 s na usługę, bez ponowień i circuit breakera (zgodnie z zakresem LAB3).

## Autorzy i AI (LAB3)

- **Wkład:** Julia — rejestracja w Eurece, sprawdzenie zajęć i karnetu (`app/eligibility.py`), limit miejsc w `repository.py`, testy LAB3 z atrapą, scenariusze ręczne na prawdziwej Eurece, dopisanie usługi do `start.ps1`, dokumentacja LAB3.
- **AI:** Claude (Anthropic) — szkic fragmentów kodu, testów i dokumentacji LAB3 na wzór pozostałych usług. Weryfikacja: `pytest -q` (`46 passed`), scenariusze ręczne z głównego README na prawdziwej Eurece z czterema usługami, sprawdzenie w logach Class i Membership Service, że zapytania faktycznie przychodzą, przeczytanie i omówienie kodu.