# Booking Service — LAB1

Czwarta usługa w systemie zarządzania klubem fitness. Obsługuje zapisy członków na zajęcia grupowe, rezygnacje, potwierdzanie obecności i listę rezerwową. Na etapie LAB1 dane są przechowywane w pamięci procesu.

## Uruchomienie i testy

Wymagania: Python 3.12 lub nowszy, PowerShell. Otwórz terminal w katalogu `booking-service`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8104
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

### 1.7. Przyszłe wywołanie HTTP (niezaimplementowane na LAB1)
- nadawca: Booking Service, odbiorca: Class Service,
- kiedy: przy `POST /bookings`, przed zapisem,
- metoda i ścieżka: `GET /classes/{class_id}`, np. `GET /classes/C-001`,
- żądanie: brak body,
- odpowiedź 200:
  ```json
  {"id": "C-001", "name": "Trening obwodowy", "trainer_id": "T-001", "starts_at": "2026-11-20T18:00:00", "ends_at": "2026-11-20T19:00:00", "capacity": 12, "status": "scheduled"}
  ```
- zajęcia `scheduled` → liczba zapisów `confirmed` mniejsza niż `capacity` i pusta lista rezerwowa → zapis `confirmed`, w przeciwnym razie `waitlisted`; zajęcia `finished` lub `cancelled` → 409, zapis nie powstaje,
- Class Service zwraca 404 → Booking Service zwraca 404 „Class not found”,
- niedostępność odbiorcy (timeout lub błąd połączenia) → 503, zapis nie powstaje.

Analogicznie Booking Service zapyta Membership Service (`GET /memberships/{membership_id}`), czy karnet jest `active` i nie jest typu `gym_only` (karnet bez zajęć grupowych).

## 2. Model i reguła biznesowa

Model `Booking`:
- `id` — `str`, nadaje serwer w formacie `B-001`, `B-002`, ...,
- `class_id` — `str`, wymagane, format `C-` i co najmniej trzy cyfry (np. `C-001`),
- `membership_id` — `str`, wymagane, format `M-` i co najmniej trzy cyfry (np. `M-001`),
- `status` — nadaje serwer: `confirmed`, `waitlisted`, `cancelled` albo `attended`,
- `created_at` — data i godzina zapisu, nadaje serwer; wyznacza kolejność na liście rezerwowej.

Dane początkowe (tworzone przy każdym starcie):
- `B-001` — zajęcia `C-001`, karnet `M-001`, `confirmed`, 2026-11-15 10:00,
- `B-002` — zajęcia `C-001`, karnet `M-002`, `waitlisted`, 2026-11-15 11:00,
- `B-003` — zajęcia `C-001`, karnet `M-003`, `waitlisted`, 2026-11-15 12:00,
- `B-004` — zajęcia `C-002`, karnet `M-001`, `cancelled`, 2026-11-10 09:00.

**Reguła biznesowa — lista rezerwowa i awans:** gdy członek z potwierdzonym miejscem (`confirmed`) rezygnuje, jego miejsce dostaje pierwsza osoba z listy rezerwowej tych samych zajęć (najwcześniejszy `created_at`). Obie zmiany są wykonywane razem. Nowy zapis na zajęcia, na które ktoś już czeka, trafia na koniec listy rezerwowej — nikt nie może ominąć kolejki.
- dozwolone: `PATCH /bookings/B-001/cancel` → 200, B-001 `cancelled`, B-002 awansuje na `confirmed`, na liście rezerwowej C-001 zostaje B-003,
- niedozwolone: `PATCH /bookings/B-002/attend` (zapis `waitlisted`, członek nie ma miejsca) → 409, zapisy bez zmian,
- niedozwolone: `POST /bookings` z `{"class_id": "C-001", "membership_id": "M-002"}` (M-002 ma już aktywny zapis na C-001) → 409, brak nowego zapisu.

Pozostałe reguły:
- przejścia statusu: `confirmed` → `cancelled` lub `attended`; `waitlisted` → `cancelled`; `cancelled` i `attended` są końcowe → inaczej 409,
- rezygnacja z listy rezerwowej i potwierdzenie obecności nie zwalniają miejsca, więc nikt nie awansuje,
- członek może mieć tylko jeden aktywny zapis (`confirmed` lub `waitlisted`) na te same zajęcia; po rezygnacji może zapisać się ponownie.

Na LAB1 usługa nie zna limitu miejsc zajęć (należy do Class Service), dlatego nowy zapis dostaje `confirmed`, chyba że na zajęcia czeka już lista rezerwowa. Decyzja na podstawie limitu dojdzie razem z wywołaniem z sekcji 1.7. Wszystkie warunki odrzucenia są sprawdzane przed zmianą magazynu.

## 3. Kontrakt API

| Metoda | Ścieżka | Znaczenie | Sukces | Błędy |
|---|---|---|---|---|
| GET | `/health` | Status i nazwa usługi | 200 | — |
| GET | `/bookings` | Lista zapisów, opcjonalne filtry `?class_id=` i `?membership_id=` | 200 (także `[]`) | — |
| GET | `/bookings/{booking_id}` | Szczegóły zapisu | 200 | 404 |
| POST | `/bookings` | Zapis na zajęcia | 201 | 409, 422 |
| PATCH | `/bookings/{booking_id}/cancel` | Rezygnacja (z awansem z listy rezerwowej) | 200 | 404, 409 |
| PATCH | `/bookings/{booking_id}/attend` | Potwierdzenie obecności | 200 | 404, 409 |
| GET | `/classes/{class_id}/waitlist` | Lista rezerwowa zajęć w kolejności | 200 (także `[]`) | — |

Pola żądań:
- `POST /bookings` — body: `class_id` (`str`, format `C-001`), `membership_id` (`str`, format `M-001`); oba wymagane.
- `PATCH /bookings/{booking_id}/cancel`, `PATCH /bookings/{booking_id}/attend` — bez body.

Odpowiedź sukcesu endpointów domenowych to obiekt `Booking` (lub lista takich obiektów). `GET /classes/{class_id}/waitlist` dla zajęć bez listy rezerwowej zwraca 200 i `[]` — Booking Service nie wie, czy zajęcia o tym `class_id` istnieją (to dane Class Service).

`GET /health` → 200
```json
{"status": "ok", "service": "booking-service"}
```

`GET /bookings/B-001` → 200
```json
{"id": "B-001", "class_id": "C-001", "membership_id": "M-001", "status": "confirmed", "created_at": "2026-11-15T10:00:00"}
```

`POST /bookings` z body `{"class_id": "C-003", "membership_id": "M-001"}` → 201
```json
{"id": "B-005", "class_id": "C-003", "membership_id": "M-001", "status": "confirmed", "created_at": "<data i godzina zapisu>"}
```

`POST /bookings` z body `{"class_id": "C-001", "membership_id": "M-004"}` → 201, `"status": "waitlisted"` (na C-001 czeka lista rezerwowa).

`PATCH /bookings/B-001/cancel` → 200
```json
{"id": "B-001", "class_id": "C-001", "membership_id": "M-001", "status": "cancelled", "created_at": "2026-11-15T10:00:00"}
```
a następnie `GET /bookings/B-002` → 200, `"status": "confirmed"`.

`GET /classes/C-001/waitlist` → 200 (dane początkowe)
```json
[{"id": "B-002", "class_id": "C-001", "membership_id": "M-002", "status": "waitlisted", "created_at": "2026-11-15T11:00:00"},
 {"id": "B-003", "class_id": "C-001", "membership_id": "M-003", "status": "waitlisted", "created_at": "2026-11-15T12:00:00"}]
```

Błędy:

`GET /bookings/B-999` → 404
```json
{"detail": "Booking not found"}
```

`POST /bookings` z `{"class_id": "C-001", "membership_id": "M-002"}` → 409
```json
{"detail": "Member already has an active booking for this class"}
```

`PATCH /bookings/B-002/attend` → 409
```json
{"detail": "Cannot change booking status from 'waitlisted' to 'attended'"}
```

`PATCH /bookings/B-004/cancel` → 409
```json
{"detail": "Cannot change booking status from 'cancelled' to 'cancelled'"}
```

`POST /bookings` z `{"class_id": "X-1", "membership_id": "M-001"}` → 422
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

Testy: `tests/test_health.py` (1) i `tests/test_bookings.py` (16). Fixture `client` z `tests/conftest.py` tworzy dla każdego testu nową aplikację przez `create_app(now=...)`, więc każdy test zaczyna od danych początkowych B-001–B-004, ma stałą datę zapisu (2026-11-30 12:00) i nie zależy od kolejności uruchomienia.

| Scenariusz | Stan początkowy i dokładne żądanie | Oczekiwany status, treść i stan | Wynik rzeczywisty | Reset danych |
|---|---|---|---|---|
| Health | świeża aplikacja; `GET /health` | 200, `{"status": "ok", "service": "booking-service"}` | zgodny — `test_health` | nowa aplikacja z fixture |
| Lista i szczegóły | dane początkowe; `GET /bookings`, `GET /bookings/B-001`, `GET /bookings?class_id=C-002` | 200; B-001–B-004; B-001 z pełnymi polami; filtr zwraca tylko B-004 | zgodny — `test_list_and_details`, `test_list_can_be_filtered_by_class_and_member` | nowa aplikacja z fixture |
| Zapis → odczyt | dane początkowe; `POST /bookings` `{"class_id": "C-003", "membership_id": "M-001"}`, potem `GET /bookings/B-005` | 201, `B-005`, `confirmed`; GET → 200, `confirmed` | zgodny — `test_create_then_read` | nowa aplikacja z fixture |
| Brak zasobu | dane początkowe; `GET /bookings/B-999`, `PATCH /bookings/B-999/cancel` | 404, `Booking not found` | zgodny — `test_unknown_booking_returns_404`, `test_status_change_of_unknown_booking_returns_404` | nowa aplikacja z fixture |
| Błędne dane | dane początkowe; `POST /bookings` z `class_id` `X-1`; bez `membership_id` | 422 (`loc` = `class_id` / `membership_id`); nadal 4 zapisy | zgodny — `test_invalid_ids_return_422_and_keep_store` | nowa aplikacja z fixture |
| Konflikt | dane początkowe; `POST /bookings` `{"class_id": "C-001", "membership_id": "M-002"}` | 409, `Member already has an active booking for this class`; statusy bez zmian | zgodny — `test_duplicate_active_booking_returns_409_and_keeps_store` | nowa aplikacja z fixture |
| Reguła biznesowa: dozwolona i niedozwolona operacja | dane początkowe; `PATCH /bookings/B-001/cancel`; `PATCH /bookings/B-002/attend` | 200, B-001 `cancelled`, B-002 `confirmed`, lista rezerwowa C-001 = [B-003]; 409, statusy bez zmian | zgodny — `test_cancel_confirmed_promotes_first_waitlisted`, `test_attend_waitlisted_booking_returns_409_and_keeps_state` | nowa aplikacja z fixture |
| Restart | Uvicorn na porcie 8104 bez `--reload`, dane początkowe; `PATCH /bookings/B-001/cancel`, `GET /bookings`, `Ctrl+C`, ponowny start, `GET /bookings` | przed restartem B-001 `cancelled`, B-002 `confirmed`; po restarcie dane początkowe: B-001 `confirmed`, B-002 `waitlisted` | zgodny — sprawdzony ręcznie: przed restartem B-001 `cancelled`, B-002 `confirmed`, B-003 `waitlisted`, B-004 `cancelled`; po restarcie B-001 `confirmed`, B-002 `waitlisted`, B-003 `waitlisted`, B-004 `cancelled` | restart procesu |

Pozostałe testy reguł: `test_new_booking_joins_existing_waitlist` (nowy zapis na C-001 trafia na koniec listy rezerwowej), `test_member_can_book_again_after_cancellation`, `test_cancel_waitlisted_does_not_promote_anyone`, `test_cancel_cancelled_booking_returns_409_and_keeps_state`, `test_attend_confirmed_booking` (obecność nie zwalnia miejsca), `test_attended_booking_cannot_be_cancelled`, `test_waitlist_is_ordered_and_empty_list_is_200`.

Wynik testów (`.\.venv\Scripts\python.exe -m pytest -q`): 17 passed.

### Sprawdzenie ręczne przez HTTP

Uvicorn na porcie 8104 bez `--reload`, dane początkowe. GET przez `curl.exe -i`, POST i PATCH przez Swagger UI (`http://localhost:8104/docs`).

| Scenariusz | Żądanie | Oczekiwany wynik | Wynik rzeczywisty                                                                                                                                                                                                                                                                                                                                                                             |
|---|---|---|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Health | `GET /health` | 200, `booking-service` | zgodny: 200, `{"status":"ok","service":"booking-service"}`                                                                                                                                                                                                                                                                                                                                    |
| Brak zasobu | `GET /bookings/B-999` | 404, `Booking not found` | zgodny: 404, `{"detail":"Booking not found"}`                                                                                                                                                                                                                                                                                                                                                 |
| Błędne dane | `POST /bookings` `{"class_id": "X-1", "membership_id": "M-001"}` | 422, `loc` = `["body", "class_id"]` | zgodny: 422, `"loc": ["body", "class_id"]`                                                                                                                                                                                                                                                                                                                                                    |
| Konflikt | `POST /bookings` `{"class_id": "C-001", "membership_id": "M-002"}` | 409, `Member already has an active booking for this class` | zgodny: 409, `"detail": "Member already has an active booking for this class"`                                                                                                                                                                                                                                                                                                                |
| Zapis → odczyt | `POST /bookings` `{"class_id": "C-003", "membership_id": "M-001"}`, potem `GET /bookings/B-005` | 201, `B-005`, `confirmed`; GET → 200 | zgodny: 201, `B-005`; GET → 200, `"status":"confirmed"`                                                                                                                                                                                                                                                                                                                                       |
| Kolejka | `POST /bookings` `{"class_id": "C-001", "membership_id": "M-004"}`, potem `GET /classes/C-001/waitlist` | 201, `B-006`, `waitlisted`; lista: B-002, B-003, B-006 | zgodny: 201, `B-006`, `"status":"waitlisted"`; lista rezerwowa C-001: B-002, B-003, B-006                                                                                                                                                                                                                                                                                                     |
| Reguła: niedozwolone | `PATCH /bookings/B-002/attend` | 409, `Cannot change booking status from 'waitlisted' to 'attended'` | zgodny: 409, `"detail": "Cannot change booking status from 'waitlisted' to 'attended'"`                                                                                                                                                                                                                                                                                                       |
| Reguła: status końcowy | `PATCH /bookings/B-001/attend`, potem `PATCH /bookings/B-001/cancel` | 200 `attended`; 409, zapis bez zmian | zgodny: 200 `attended`; 409, `"detail": "Cannot change booking status from 'attended' to 'cancelled'"` (obecność jest statusem końcowym)                                                                                                                                                                                                                                                      |
| Reguła: awans | `PATCH /bookings/B-001/cancel`, potem `GET /bookings/B-002`, `GET /classes/C-001/waitlist` | 200, B-001 `cancelled`; B-002 `confirmed`; lista: B-003 | zgodny: 200, B-001 `"status": "cancelled"`; GET B-002 → `"status":"confirmed"`; lista rezerwowa C-001: B-003 |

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
| [FastAPI — Handling Errors: Install custom exception handlers](https://fastapi.tiangolo.com/tutorial/handling-errors/#install-custom-exception-handlers) | jednolita zamiana wyjątków domenowych na 404 i 409 bez powtarzania `try/except` w każdym endpoincie | `@app.exception_handler(NotFound)` → 404 i `@app.exception_handler(Conflict)` → 409 w `main.py`; magazyn zgłasza wyjątki domenowe | `test_unknown_booking_returns_404`, `test_duplicate_active_booking_returns_409_and_keeps_store`; ręcznie w `/docs` (tabela „Sprawdzenie ręczne”) |
| [Pydantic — Fields: String constraints](https://docs.pydantic.dev/latest/concepts/fields/#string-constraints) | odrzucenie identyfikatorów w złym formacie przed wejściem do magazynu | `Field(pattern=r"^C-\d{3,}$")` dla `class_id`, `Field(pattern=r"^M-\d{3,}$")` dla `membership_id` w `BookingCreate` | `test_invalid_ids_return_422_and_keep_store`; ręcznie `{"class_id": "X-1", ...}` → 422 |

## 7. Ograniczenia, autorzy i AI

Dane są przechowywane w pamięci procesu — restart (także wywołany przez `--reload`) usuwa zmiany i przywraca dane początkowe. Dwie instancje uruchomione na różnych portach mają osobne magazyny i nie współdzielą stanu. Inne ograniczenia:
- usługa nie zna limitu miejsc zajęć — nowy zapis dostaje `confirmed`, chyba że na zajęcia czeka już lista rezerwowa; limit z Class Service dojdzie w kolejnych etapach (sekcja 1.7),
- usługa nie sprawdza, czy zajęcia `class_id` istnieją i są zaplanowane ani czy karnet `membership_id` jest ważny — to dane innych usług,
- potwierdzenie obecności nie sprawdza, czy zajęcia już się odbyły, a rezygnacja nie ma limitu czasu przed zajęciami,
- magazyn nie jest zabezpieczony przed równoczesnymi zapisami (dwa równoległe żądania mogą np. obie trafić na pustą listę rezerwową),
- pytest wyświetla `DeprecationWarning` z biblioteki Starlette, niezwiązany z kodem usługi.

- Autorzy i wkład: Julia - Booking Service na etapie LAB1: projekt domeny i reguły listy rezerwowej, model, magazyn w pamięci, endpointy, testy, sprawdzenie ręczne i README. Dominik - W PLANACH -> przegląd projektu usługi; planowany etap LAB2 (baza SQLite i cache Redis)..
- AI: Claude (Anthropic) - szkic kodu, testów i README na wzór pozostałych usług projektu. Weryfikacja: `pytest -q`, ręczne sprawdzenie endpointów i kodów 404/409/422 w `/docs` i przez `curl.exe`, eksperyment z restartem, przeczytanie i omówienie każdego fragmentu kodu.
