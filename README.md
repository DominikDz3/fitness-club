# Fitness Club — system mikrousług

Projekt przedmiotu „Projektowanie aplikacji webowych opartych o mikrousługi”. System zarządzania klubem fitness podzielony na niezależne usługi FastAPI, każda z własną bazą SQLite, cache Redis i rejestracją w Eurece.

| Usługa | Katalog | Port | Nazwa w Eurece | Odpowiedzialność | Autor | Dokumentacja LAB1–LAB2 |
|---|---|---:|---|---|---|---|
| Membership Service | `membership-service/` | 8101 | `MEMBERSHIP-SERVICE` | karnety członków i ich ważność | Dominik (LAB1), Julia (LAB2) | [README](membership-service/README.md) |
| Trainer Service | `trainer-service/` | 8102 | `TRAINER-SERVICE` | trenerzy, bloki dostępności, treningi personalne | Dominik | [README](trainer-service/README.md) |
| Class Service | `class-service/` | 8103 | `CLASS-SERVICE` | zajęcia grupowe, terminy, limity miejsc | Julia | [README](class-service/README.md) |
| Booking Service | `booking-service/` | 8104 | `BOOKING-SERVICE` | zapisy na zajęcia, lista rezerwowa | Julia (LAB1, LAB3), Dominik (LAB2) | [README](booking-service/README.md) |

Każda usługa ma własne API, własną bazę (`app.db`, `trainer.db`, `class.db`, `booking.db`) i własny prefiks kluczy w Redis. Żadna usługa nie czyta ani nie zapisuje tabel innej usługi — dane innej usługi pobiera przez jej API.

## Etap LAB3 — rejestracja i odnajdywanie usług

### Usługi i granice odpowiedzialności

| Usługa | Odpowiedzialność | Właściciel danych | Nazwa w Eurece | Port |
|---|---|---|---|---:|
| Membership Service | karnety członków, ich ważność, zawieszanie i wznawianie | tabela `memberships` (tylko ta usługa zapisuje) | `MEMBERSHIP-SERVICE` | 8101 |
| Trainer Service | trenerzy i ich status, bloki dostępności, treningi personalne | tabele `trainers`, `availability_blocks`, `training_sessions` | `TRAINER-SERVICE` | 8102 |
| Class Service | zajęcia grupowe: termin, prowadzący trener, limit miejsc, status | tabela `group_classes` | `CLASS-SERVICE` | 8103 |
| Booking Service | zapisy członków na zajęcia, lista rezerwowa i awans z niej, obecność | tabela `bookings` | `BOOKING-SERVICE` | 8104 |

W LAB3 działają cztery przepływy między usługami:
- **Trainer -> Membership:** przy umówieniu treningu personalnego (`POST /sessions`) Trainer Service sprawdza karnet. Karnet należy do Membership Service, więc Trainer Service przechowuje tylko `membership_id`.
- **Class -> Trainer:** przy tworzeniu zajęć grupowych (`POST /classes`) Class Service **rezerwuje termin trenera** w Trainer Service, a przy odwołaniu zajęć go zwalnia. Trainer Service jest jedynym właścicielem kalendarza trenera (dostępność, treningi personalne i zajęcia grupowe), więc tylko on sprawdza kolizje. Class Service przechowuje tylko `trainer_id`.
- **Booking -> Class** i **Booking -> Membership:** przy zapisie na zajęcia (`POST /bookings`) Booking Service pobiera zajęcia (status, termin, limit miejsc) i karnet (status, typ, okres ważności). Limit miejsc decyduje, czy członek dostaje miejsce (`confirmed`), czy trafia na listę rezerwową (`waitlisted`). Booking Service przechowuje tylko `class_id` i `membership_id`.

We wszystkich przypadkach usługa wywołująca zna tylko **nazwę logiczną** usługi docelowej; jej adres pobiera z rejestru Eureka. Żądanie biznesowe nie przechodzi przez Eurekę — idzie bezpośrednio do odnalezionej instancji.

```mermaid
flowchart LR
    K["Klient HTTP"]
    M["Membership Service :8101"]
    T["Trainer Service :8102"]
    C["Class Service :8103"]
    B["Booking Service :8104"]
    E["Eureka Server :8761"]
    K -->|"POST /sessions"| T
    K -->|"POST /classes"| C
    K -->|"POST /bookings"| B
    T -->|"GET /memberships/{id}"| M
    C -->|"POST / DELETE /trainers/{id}/reservations"| T
    B -->|"GET /classes/{id}"| C
    B -->|"GET /memberships/{id}"| M
    M -.->|"rejestracja, heartbeat"| E
    T -.->|"rejestracja, heartbeat, pobieranie rejestru"| E
    C -.->|"rejestracja, heartbeat, pobieranie rejestru"| E
    B -.->|"rejestracja, heartbeat, pobieranie rejestru"| E
```

Linie ciągłe to żądania domenowe, przerywane — komunikacja z rejestrem. Baza SQLite i cache Redis każdej usługi pozostają jej prywatnymi zasobami z LAB2.

### Konfiguracja i uruchomienie

- **Wersje:** Python 3.12 lub nowszy (sprawdzone na 3.13.5), FastAPI, SQLAlchemy 2.0, redis-py, `py-eureka-client==0.13.3` (w `requirements.txt` każdej usługi). Eureka Server z pakietu pomocniczego LAB3: Spring Boot 4.1.1, Spring Cloud 2025.1.3, Java 21.
- **Adres Eureka Server:** `http://127.0.0.1:8761` (panel: http://127.0.0.1:8761/); klient używa `eureka_context="/eureka"`.
- **Sposób uruchomienia rejestru:** Docker Compose z pakietu `lab3-support` (obraz sam buduje serwer). Pakiet nie jest częścią repozytorium; należy go rozpakować obok, np. `D:\GitHub\lab3-support`.
- **Cykl życia klienta Eureki:** w każdej usłudze `create_app(database_url=None, redis_client=None, eureka_client=None)`. Dotychczasowy `lifespan` z LAB2 nazywa się `storage_lifespan`; nowy `lifespan` wykonuje kolejno: przygotowanie bazy i Redis -> `eureka_client.start()` (rejestracja) -> obsługa żądań -> `eureka_client.stop()` (wyrejestrowanie) -> zamknięcie Redis i bazy. Klient Eureki jest tworzony raz na instancję aplikacji w `app/eureka.py`; w testach wstrzykiwana jest atrapa `FakeEurekaClient`.

Konfiguracja instancji (zmienne środowiskowe, każda usługa w osobnym terminalu):

| Zmienna | Membership | Trainer | Class | Booking | Znaczenie |
|---|---|---|---|---|---|
| `EUREKA_SERVER_URL` | `http://127.0.0.1:8761` | `http://127.0.0.1:8761` | `http://127.0.0.1:8761` | `http://127.0.0.1:8761` | adres rejestru, bez `/eureka` |
| `SERVICE_NAME` | `MEMBERSHIP-SERVICE` | `TRAINER-SERVICE` | `CLASS-SERVICE` | `BOOKING-SERVICE` | nazwa logiczna w Eurece |
| `SERVICE_PORT` | `8101` | `8102` | `8103` | `8104` | port zgłaszany do rejestru — musi być równy `uvicorn --port` |
| `INSTANCE_IP` | `127.0.0.1` | `127.0.0.1` | `127.0.0.1` | `127.0.0.1` | adres osiągalny dla innych usług (domyślny) |
| `INSTANCE_HOST` | `localhost` | `localhost` | `localhost` | `localhost` | nazwa hosta w zgłoszeniu (domyślna) |
| `CACHE_PREFIX` | `lab2:fitness-club:membership-service` | `lab2:fitness-club:trainer-service` | `lab2:fitness-club:class-service` | `lab2:fitness-club:booking-service` | prefiks kluczy Redis (LAB2) |

Wszystkie usługi czytają te same nazwy zmiennych, dlatego **każdą usługę uruchamiamy w osobnym terminalu** — inaczej usługa mogłaby zarejestrować się pod nazwą lub portem innej usługi. Nie ma sekretów; wszystkie adresy są lokalne.

**Najprościej:** skrypt `start.ps1` w katalogu głównym uruchamia Redis, Eurekę i wszystkie cztery usługi, każdą w osobnym oknie z właściwymi zmiennymi (pakiet `lab3-support` musi leżeć obok repozytorium albo trzeba podać `-SupportDir`):

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1          # dane z poprzedniego uruchomienia
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Fresh   # od czystych baz (dane startowe)
```

Ręcznie — kolejność uruchomienia:

```powershell
# Terminal 1 — Redis (LAB2) i Eureka (w katalogu lab3-support)
docker start lab2-redis
docker compose up --build -d eureka        # pierwszy raz kilka minut
# panel: http://127.0.0.1:8761/

# Terminal 2 — Membership Service (w katalogu membership-service)
$env:EUREKA_SERVER_URL = 'http://127.0.0.1:8761'
$env:SERVICE_NAME = 'MEMBERSHIP-SERVICE'
$env:SERVICE_PORT = '8101'
$env:CACHE_PREFIX = 'lab2:fitness-club:membership-service'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8101

# Terminal 3 — Trainer Service (w katalogu trainer-service)
$env:EUREKA_SERVER_URL = 'http://127.0.0.1:8761'
$env:SERVICE_NAME = 'TRAINER-SERVICE'
$env:SERVICE_PORT = '8102'
$env:CACHE_PREFIX = 'lab2:fitness-club:trainer-service'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8102

# Terminal 4 — Class Service (w katalogu class-service)
$env:EUREKA_SERVER_URL = 'http://127.0.0.1:8761'
$env:SERVICE_NAME = 'CLASS-SERVICE'
$env:SERVICE_PORT = '8103'
$env:CACHE_PREFIX = 'lab2:fitness-club:class-service'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8103

# Terminal 5 — Booking Service (w katalogu booking-service)
$env:EUREKA_SERVER_URL = 'http://127.0.0.1:8761'
$env:SERVICE_NAME = 'BOOKING-SERVICE'
$env:SERVICE_PORT = '8104'
$env:CACHE_PREFIX = 'lab2:fitness-club:booking-service'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8104
```

Pierwsze uruchomienie usługi: w jej katalogu `python -m venv .venv` i `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`. Usługi uruchamiamy bez `--reload`, żeby eksperymenty nie były zakłócane dodatkowymi restartami.

Testy automatyczne (każda usługa osobno, w jej katalogu; nie wymagają Eureki, Redis ani Dockera):

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Zatrzymanie i reset: `Ctrl+C` w terminalach usług; `docker compose down` w `lab3-support` (Eureka); `docker stop lab2-redis`. Reset danych usługi: usunięcie jej pliku bazy (`app.db`, `trainer.db`, `class.db`, `booking.db`) przy zatrzymanym procesie.

### Kontrakt komunikacji między usługami

#### Trainer → Membership

- **usługa wywołująca:** Trainer Service, w `POST /sessions`, przed sprawdzeniem reguł lokalnych i zapisem sesji (`app/membership_client.py`),
- **nazwa logiczna odnajdywanej usługi:** `MEMBERSHIP-SERVICE`,
- **metoda i ścieżka:** `GET /memberships/{membership_id}`, np. `GET /memberships/M-001`,
- **dane wejściowe i odpowiedź:** bez body; Trainer Service odczytuje z odpowiedzi tylko `id`, `status`, `valid_from`, `valid_to`,
- **obsługa błędów zależności:**

  | Sytuacja | Odpowiedź Trainer Service |
  |---|---|
  | karnet `active`, data treningu w okresie ważności | sprawdzenie reguł lokalnych, potem 201 |
  | karnet w innym statusie | 409 `Membership is not active (status '...')` |
  | data treningu poza `valid_from`–`valid_to` | 409 `Membership is not valid on the session date` |
  | Membership zwraca 404 | 404 `Membership not found` |
  | Membership zwraca inny błąd HTTP | 502 `Membership Service returned an HTTP error` |
  | odpowiedź bez wymaganych pól | 502 `Membership Service returned an invalid response` |
  | brak instancji, brak połączenia, timeout | 503 `Membership Service is unavailable` |

- **timeout wywołania:** 3 s (`timeout=3` w `do_service`).

#### Class → Trainer (rezerwacja terminu)

Do tagu `lab3` Class Service tylko odczytywał trenera (`GET /trainers/{id}`), a kolizje sprawdzał sam, wyłącznie między zajęciami grupowymi — trening personalny i zajęcia w tej samej godzinie nie były wykrywane. Po uwadze prowadzącego kalendarz trenera ma jednego właściciela: Trainer Service (kontrakt w README Trainer Service, sekcja 1.8).

- **usługa wywołująca:** Class Service (`app/trainer_client.py`),
- **nazwa logiczna odnajdywanej usługi:** `TRAINER-SERVICE`,
- **`POST /classes`:** walidacja Pydantic (422) → Class Service nadaje `class_id` → `POST /trainers/{trainer_id}/reservations` z `{"class_id": "C-003", "starts_at": "...", "ends_at": "..."}` → po 201 (nowa rezerwacja) lub 200 (ta sama rezerwacja już istnieje, np. przy ponowieniu) zapis zajęć w bazie,
- **kompensacja:** gdy zapis zajęć się nie uda, gdy odpowiedź na rezerwację nie dotrze (brak połączenia, timeout — rezerwacja mogła powstać) albo gdy odpowiedź jest niepoprawna, Class Service wysyła `DELETE /trainers/{trainer_id}/reservations/{class_id}`,
- **`PATCH /classes/{id}/cancel`:** sprawdzenie lokalne (404 / 409) → `DELETE` rezerwacji (Trainer zawsze odpowiada 204, więc można ponawiać) → odwołanie zajęć w bazie; gdy Trainer Service nie odpowiada — 503 i zajęcia **zostają** `scheduled` (nigdy odwołane zajęcia z wiszącą rezerwacją). `finish` nie zwalnia terminu — zajęcia zostają w planie trenera jako historia,
- **obsługa odpowiedzi:**

  | Sytuacja | Odpowiedź Class Service |
  |---|---|
  | Trainer 201 / 200 | zapis zajęć, 201 |
  | Trainer 404 | 404 `Trainer not found` |
  | Trainer 409 (trener nieaktywny, termin poza dostępnością, kolizja z treningiem lub innymi zajęciami) | 409 z komunikatem z Trainer Service, np. `Class is outside trainer availability`, `Trainer already has a session at this time`, `Trainer leads a group class at this time` |
  | Trainer 422 / inny błąd HTTP | 502 `Trainer Service returned an HTTP error` |
  | odpowiedź bez wymaganych pól | kompensacja, 502 `Trainer Service returned an invalid response` |
  | brak instancji, brak połączenia, timeout | kompensacja, 503 `Trainer Service is unavailable` |

- **timeout wywołania:** 3 s; żądania z treścią mają nagłówek `Content-Type: application/json`.

#### Booking -> Class i Booking -> Membership

- **usługa wywołująca:** Booking Service, w `POST /bookings`, po walidacji Pydantic, a przed regułami lokalnymi i zapisem (`app/eligibility.py`); najpierw Class Service, potem Membership Service — gdy zajęcia odrzucą zapis, karnet nie jest już sprawdzany,
- **nazwy logiczne odnajdywanych usług:** `CLASS-SERVICE` i `MEMBERSHIP-SERVICE`,
- **metody i ścieżki:** `GET /classes/{class_id}` oraz `GET /memberships/{membership_id}`,
- **dane wejściowe i odpowiedź:** bez body; Booking Service odczytuje z zajęć tylko `id`, `starts_at`, `capacity`, `status`, a z karnetu `id`, `type`, `status`, `valid_from`, `valid_to`,
- **obsługa błędów zależności i reguły:**

  | Sytuacja | Odpowiedź Booking Service |
  |---|---|
  | zajęcia `scheduled`, karnet `active`, typ i termin pasują | reguły lokalne, potem 201: `confirmed`, gdy liczba zapisów `confirmed` < `capacity` i lista rezerwowa jest pusta, w przeciwnym razie `waitlisted` |
  | Class zwraca 404 / Membership zwraca 404 | 404 `Class not found` / `Membership not found` |
  | zajęcia w innym statusie | 409 `Class is not open for booking (status '...')` |
  | karnet w innym statusie | 409 `Membership is not active (status '...')` |
  | karnet `gym_only` | 409 `Membership type 'gym_only' does not include group classes` |
  | data zajęć poza `valid_from`–`valid_to` | 409 `Membership is not valid on the class date` |
  | karnet `morning`, zajęcia od 12:00 | 409 `Membership type 'morning' allows only classes starting before 12:00` |
  | inny błąd HTTP / odpowiedź bez wymaganych pól | 502 `Class Service returned an HTTP error` / `... returned an invalid response` (analogicznie Membership) |
  | brak instancji, brak połączenia, timeout | 503 `Class Service is unavailable` / `Membership Service is unavailable` |

- **timeout wywołania:** 3 s dla każdej z dwóch usług.

Wspólne zasady wszystkich przepływów: `strict_service_error_policy=False`, żeby 404 z usługi docelowej nie zamieniło się w błąd instancji; `HTTPError` jest obsługiwany przed `URLError` (jest jego podklasą); przy każdym błędzie zależności nic nie jest zapisywane, a odpowiedź nie zawiera tracebacku. Endpoint wywołujący jest `async def`, a synchroniczny zapis SQLAlchemy wykonuje się przez `run_in_threadpool`.

Przebieg rejestracji i żądania biznesowego (na przykładzie Class -> Trainer):

```mermaid
sequenceDiagram
    participant K as Klient
    participant C as Class Service
    participant E as Eureka
    participant T as Trainer Service
    T->>E: rejestracja TRAINER-SERVICE, heartbeat
    C->>E: rejestracja CLASS-SERVICE, pobranie rejestru
    E-->>C: lista instancji (lokalna kopia, odświeżana okresowo)
    K->>C: POST /classes {"trainer_id": "T-001", ...}
    C->>C: walidacja Pydantic (422), nadanie class_id
    C->>T: POST /trainers/T-001/reservations (adres z kopii rejestru)
    alt termin wolny
        T-->>C: 201 rezerwacja
        C->>C: zapis zajęć w SQLite
        C-->>K: 201
    else brak trenera / kolizja, nieaktywny, poza dostępnością
        T-->>C: 404 / 409
        C-->>K: 404 / 409 (komunikat z Trainer Service)
    else brak połączenia lub timeout
        C->>T: DELETE /trainers/T-001/reservations/{class_id} (kompensacja)
        C-->>K: 503
    end
```

### Wyniki weryfikacji

Ręczne próby na prawdziwej Eurece (Docker Compose), Redis 7 w Dockerze, usługi bez `--reload`, każda w osobnym terminalu. Żądania przez `curl.exe -i` i Swagger UI (`/docs` każdej usługi).

#### Rejestracja

| Scenariusz | Stan początkowy i żądanie | Oczekiwany wynik | Wynik rzeczywisty | Przywrócenie stanu |
|---|---|---|---|---|
| Rejestracja | uruchomienie Eureki, potem Membership, Trainer i Class; odświeżenie panelu `http://127.0.0.1:8761/` | `MEMBERSHIP-SERVICE`, `TRAINER-SERVICE`, `CLASS-SERVICE` — każda `UP`, właściwe porty | zgodny: panel pokazuje `CLASS-SERVICE` (`127.0.0.1:class-service:8103`), `MEMBERSHIP-SERVICE` (`127.0.0.1:membership-service:8101`), `TRAINER-SERVICE` (`127.0.0.1:trainer-service:8102`) — każda `UP (1)`| — |
| Wyrejestrowanie | `Ctrl+C` w terminalu jednej usługi, obserwacja panelu | wpis znika po chwili (wyrejestrowanie przy poprawnym zamknięciu) | zgodny: po `Ctrl+C` w Trainer Service (13:22:57) wpis `TRAINER-SERVICE` zniknął z panelu o 13:23:55 — ok. 58 s | ponowne uruchomienie usługi |

#### Przepływ Trainer → Membership

| Scenariusz                              | Stan początkowy i żądanie                                                                       | Oczekiwany wynik                                                  | Wynik rzeczywisty                                                                                                                                                                  | Przywrócenie stanu              |
|-----------------------------------------|-------------------------------------------------------------------------------------------------|-------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|---------------------------------|
| Odnajdywanie                            | wszystkie usługi `UP`; `POST /sessions` dla T-001, karnet `M-001`, termin w bloku dostępności   | 201, sesja zapisana                                               | zgodny: 201, `S-002`, T-001, M-001, 2026-11-16 10:00–11:00, `scheduled`                                                                                                            | usunięcie `trainer.db`          |
| Brak zasobu                             | `POST /sessions` z `membership_id` `M-999`                                                      | 404 `Membership not found`, sesja nie powstaje                    | zgodny: 404; liczba sesji bez zmian (2); treść `detail` sprawdza test `test_unknown_membership_returns_404_and_no_session`                                                         | —                               |
| Reguła zależna od danych innej usługi   | `POST /sessions` z karnetem `M-002` (ważny do 2026-11-30, w dniu próby `expired`)                                               | 409 `Membership is not active (status 'expired')`               | zgodny: `GET /memberships/M-002 → expired`; `POST /sessions → 409`; liczba sesji bez zmian (2); treść `detail` sprawdza test `test_suspended_membership_returns_409_and_no_session` | —                               |
| Awaria zależności                       | `Ctrl+C` tylko w Membership Service; ponowienie `POST /sessions`; `GET /health` Trainer Service | 503 `Membership Service is unavailable`; health Trainer nadal 200 | zgodny: 503; GET /health Trainer → 200 {"status":"ok","service":"trainer-service"}; liczba sesji bez zmian (2)                                                                     | ponowne uruchomienie Membership |
| Ponowne uruchomienie usługi wywoływanej | uruchomienie Membership, oczekiwanie na odświeżenie rejestru, ponowienie żądania                | ponownie 201                                                      | zgodny: od startu Membership żądanie ponawiane co 5 s - 503 do 52 s, 201 (`S-003`) po ok. 58 s (odświeżenie rejestru w Eurece i w kliencie Trainer Service)                          | —                               |

#### Przepływ Class → Trainer (rezerwacja terminu)

Uruchomienie przez `start.ps1 -Fresh` na gałęzi z kalendarzem trenera. Dane startowe: T-001 aktywny z dostępnością tylko 2026-11-16, T-002 nieaktywny, trening S-001 (T-001, 2026-11-16 09:00–10:00). Zajęcia przez Swagger UI Class Service, treningi i dostępność przez Swagger UI Trainer Service, plan trenera przez `curl.exe http://localhost:8102/trainers/T-001/schedule`. (Wyniki z tagu `lab3`, gdy Class Service tylko odczytywał trenera przez `GET /trainers/{id}`, są w historii repozytorium.)

| Scenariusz | Stan początkowy i żądanie | Oczekiwany wynik | Wynik rzeczywisty | Przywrócenie stanu |
|---|---|---|---|---|
| Termin poza dostępnością | `POST /classes` Zumba, T-001, 2026-12-10 10:00–11:00 | 409 `Class is outside trainer availability` | zgodny: 409 `Class is outside trainer availability`; w logu Trainer `POST /trainers/T-001/reservations` 409 | usunięcie baz (`-Fresh`) |
| Odnajdywanie i rezerwacja | `POST /trainers/T-001/availability` 2026-12-10 08:00–20:00; ponownie `POST /classes` jak wyżej; plan trenera | 201 `A-003`; 201 zajęcia; w planie wpis `class` | zgodny: 201 `A-003`; 201 `C-003`; w logu Trainer `POST /trainers/T-001/reservations` 201; plan T-001: `{"kind":"class","id":"C-003","starts_at":"2026-12-10T10:00:00",...}` | — |
| Trening w terminie zajęć (kalendarz w Trainer) | `POST /sessions` T-001, M-001, 2026-12-10 10:00–11:00 | 409 `Trainer leads a group class at this time` | zgodny: 409 `Trainer leads a group class at this time` | — |
| Brak zasobu | `POST /classes` z `trainer_id` `T-999` | 404 `Trainer not found` | zgodny: 404 `Trainer not found`; w logu Trainer `POST /trainers/T-999/reservations` 404 | — |
| Reguła zależna od danych innej usługi | `POST /classes` z `trainer_id` `T-002` | 409 `Trainer is inactive` | zgodny: 409 `Trainer is inactive`; w logu Trainer `POST /trainers/T-002/reservations` 409 | — |
| Odwołanie zwalnia termin | `PATCH /classes/C-003/cancel`; plan trenera; `POST /sessions` jak wyżej | 200 `cancelled`; brak `C-003` w planie; trening 201 | zgodny: 200 `cancelled`; w logu Trainer `DELETE /trainers/T-001/reservations/C-003` 204; plan T-001 zawiera już tylko S-001; `POST /sessions` → 201 `S-002` | — |
| Zajęcia w terminie treningu | `POST /classes` Pilates, T-001, 2026-12-10 10:30–11:30 (trening S-002 10:00–11:00) | 409 `Trainer already has a session at this time` | zgodny: 409 `Trainer already has a session at this time` | — |
| Awaria zależności — tworzenie | `POST /classes` Joga 14:00–15:00 → 201 `C-004`; `Ctrl+C` w Trainer (21:34:48); `POST /classes` Joga 16:00–17:00; `GET /health` Class | 503, zajęcia nie powstają, próba kompensacji; health 200 | zgodny: 201 `C-004`; 503 `Trainer Service is unavailable` (21:34:59); w logu Class `Compensation failed: reservation C-005 of trainer T-001 may still exist`; `GET /health` → 200 | ponowne uruchomienie Trainer |
| Awaria zależności — odwołanie | `PATCH /classes/C-004/cancel`; `GET /classes/C-004` | 503; zajęcia nadal `scheduled` | zgodny: 503 `Trainer Service is unavailable` (21:35:26); `GET /classes/C-004` → `"status":"scheduled"` | — |
| Ponowne uruchomienie usługi wywoływanej | uruchomienie Trainer (21:36:53); ponawianie `POST /classes` Joga 16:00–17:00; `PATCH /classes/C-004/cancel` | ponownie 201; odwołanie 200 | zgodny: 201 `C-005` (21:37:33, ok. 40 s po uruchomieniu); odwołanie C-004 → 200 `cancelled` (21:37:43) | — |

#### Przepływ Booking -> Class i Booking -> Membership

Uruchomienie przez `start.ps1 -Fresh` (dane startowe wszystkich usług). Dane przygotowane przez API: w Class Service `C-003` (Zumba, T-001, 2026-12-10 10:00–11:00, **limit 1**) i `C-004` (Crossfit, T-001, 2026-12-11 18:00–19:00, limit 10); w Membership Service `M-003` (`open`), `M-004` (`gym_only`), `M-005` (`morning`), wszystkie ważne 2026-12-01 – 2027-02-28. Karnet startowy `M-002` jest już `expired` (automatyczne statusy, `valid_to` 2026-11-30). POST i PATCH przez Swagger UI Booking Service.

| Scenariusz | Stan początkowy i żądanie | Oczekiwany wynik | Wynik rzeczywisty | Przywrócenie stanu |
|---|---|---|---|---|
| Rejestracja | `start.ps1 -Fresh`; panel `http://127.0.0.1:8761/` | 4 usługi `UP`, w tym `BOOKING-SERVICE` na 8104 | zgodny: `BOOKING-SERVICE` (`127.0.0.1:booking-service:8104`), `CLASS-SERVICE`, `MEMBERSHIP-SERVICE`, `TRAINER-SERVICE` — każda `UP (1)` | — |
| Odnajdywanie | `POST /bookings` `{"class_id": "C-003", "membership_id": "M-001"}` | 201, `confirmed` | zgodny: 201, `B-005`, `confirmed`; w logach `GET /classes/C-003` 200 (Class) i `GET /memberships/M-001` 200 (Membership) | usunięcie baz (`-Fresh`) |
| Limit miejsc z innej usługi | `POST /bookings` `{"class_id": "C-003", "membership_id": "M-003"}` (C-003 ma 1 miejsce, zajęte przez B-005) | 201, `waitlisted` | zgodny: 201, `B-006`, `waitlisted` | — |
| Awans z listy rezerwowej | `PATCH /bookings/B-005/cancel`; `GET /bookings/B-006` | 200 `cancelled`; B-006 `confirmed` | zgodny: 200, B-005 `cancelled`; `GET /bookings/B-006` → `"status":"confirmed"` | — |
| Reguła lokalna po udanym odnalezieniu | `POST /bookings` `{"class_id": "C-003", "membership_id": "M-003"}` (M-003 ma aktywny B-006) | 409 `Member already has an active booking for this class` | zgodny: 409; oba zapytania zdalne przeszły (`GET /classes/C-003` 200, `GET /memberships/M-003` 200), odrzuciła reguła Booking Service | — |
| Brak zasobu — zajęcia | `POST /bookings` `{"class_id": "C-999", "membership_id": "M-001"}` | 404 `Class not found`, Membership nie jest pytany | zgodny: 404 `Class not found`; w logu Class `GET /classes/C-999` 404, w logu Membership brak zapytania | — |
| Brak zasobu — karnet | `POST /bookings` `{"class_id": "C-004", "membership_id": "M-999"}` | 404 `Membership not found` | zgodny: 404 `Membership not found`; w logu Membership `GET /memberships/M-999` 404 | — |
| Zajęcia odwołane | `POST /bookings` `{"class_id": "C-002", "membership_id": "M-001"}` | 409 `Class is not open for booking (status 'cancelled')` | zgodny: 409; w logu Class `GET /classes/C-002` 200, Membership nie był pytany | — |
| Karnet nieaktywny | `POST /bookings` `{"class_id": "C-004", "membership_id": "M-002"}` | 409 `Membership is not active (status 'expired')` | zgodny: 409 `Membership is not active (status 'expired')` | — |
| Karnet `gym_only` | `POST /bookings` `{"class_id": "C-004", "membership_id": "M-004"}` | 409 `Membership type 'gym_only' does not include group classes` | zgodny: 409 z tym komunikatem | — |
| Karnet `morning` | `POST /bookings` C-004 (18:00) + M-005; potem C-003 (10:00) + M-005 | 409 `Membership type 'morning' allows only classes starting before 12:00`; rano 201 | zgodny: 409 z tym komunikatem; C-003 → 201, `B-007`, `waitlisted` (miejsce zajęte przez B-006) | — |
| Awaria Class Service | `Ctrl+C` w oknie Class Service (13:17:31); `POST /bookings` `{"class_id": "C-004", "membership_id": "M-003"}`; `GET /health` Booking | 503 `Class Service is unavailable`; health Booking 200 | zgodny: 503 `Class Service is unavailable` (13:18:26); `GET /health` → 200 `{"status":"ok","service":"booking-service"}` | ponowne uruchomienie Class Service |
| Ponowne uruchomienie Class Service | uruchomienie Class Service (13:19:20), ponawianie tego samego `POST /bookings` | ponownie 201 | zgodny: 201, `B-008`, `confirmed` o 13:19:55 — ok. 35 s po uruchomieniu (odświeżenie kopii rejestru w Booking Service) | — |
| Awaria Membership Service | `Ctrl+C` w oknie Membership Service; `POST /bookings` `{"class_id": "C-004", "membership_id": "M-001"}` | 503 `Membership Service is unavailable` | zgodny: 503 `Membership Service is unavailable` (13:20:52) | ponowne uruchomienie Membership Service |
| Ponowne uruchomienie Membership Service | uruchomienie Membership Service (13:21:23), ponawianie tego samego `POST /bookings` | ponownie 201 | zgodny: 201, `B-009`, `confirmed` o 13:22:02 — ok. 39 s po uruchomieniu | — |

#### Testy automatyczne

Testy nie łączą się z Eureką: każda usługa dostaje w `create_app(eureka_client=...)` atrapę `FakeEurekaClient` z asynchronicznymi metodami `start()`, `stop()` i (w usługach wywołujących) `do_service()`. Przepływy testowane są przez `httpx.AsyncClient` z `ASGITransport` i jawnym `app.router.lifespan_context(app)`.

| Usługa | Wynik `pytest -q` | Własne testy LAB3 |
|---|---|---|
| Membership Service | `24 passed` | `test_eureka_lifecycle.py` — start i stop klienta razem z aplikacją |
| Trainer Service | `49 passed` | `test_eureka_lifecycle.py`; `test_membership_discovery.py` — wywołanie po nazwie `MEMBERSHIP-SERVICE` i ścieżce, 404, 409 (status, okres ważności), 503 (`URLError`, `TimeoutError`), 502 (błąd HTTP, zła odpowiedź), 422 bez wywołania, reguła lokalna po udanym sprawdzeniu |
| Booking Service | `46 passed` | `test_eureka_lifecycle.py`; `test_service_discovery.py` — wywołania po nazwach `CLASS-SERVICE` i `MEMBERSHIP-SERVICE` i ścieżkach, pełne zajęcia → `waitlisted`, 404 (zajęcia — bez pytania Membership, karnet), 409 (zajęcia nie `scheduled`, karnet nieaktywny, `gym_only`, poza okresem ważności, `morning` po 12:00), 503 i 502 osobno dla obu usług, zła odpowiedź Class → 502, 422 bez wywołań, reguła duplikatu po udanym sprawdzeniu |
| Class Service | `31 passed` | `test_eureka_lifecycle.py`; `test_trainer_discovery.py` — wywołanie po nazwie `TRAINER-SERVICE` i ścieżce, 404, 409 (nieaktywny trener), 503 (`URLError`, `TimeoutError`), 502 (błąd HTTP, zła odpowiedź), 422 bez wywołania, reguła kolizji po udanym sprawdzeniu |

Wcześniejsze testy LAB1 i LAB2 wszystkich usług zostały zachowane i przechodzą z atrapą Eureki.

### Ograniczenia i dokumentacja

- **Niedostępny rejestr przy starcie usługi:** usługa i tak się uruchamia — `start()` klienta zapisuje w logu ostrzeżenia (`Eureka server ... is down`, `Register error! Will try in next heartbeat`) i ponawia rejestrację przy kolejnym heartbeat. Usługa wywołująca bez kopii rejestru nie znajdzie zależności i zwraca 503.
- **Niedostępny rejestr w trakcie pracy:** wywołania mogą dalej działać na wcześniej pobranej lokalnej kopii rejestru; zatrzymanie Eureki nie jest tym samym co zatrzymanie usługi. Sprawdzone: po `docker compose stop eureka` przy działających Class i Trainer Service `POST /classes` (T-001, 2026-11-24 09:00–10:00) zwrócił 201 (`C-005`) — Class Service użył zapamiętanej kopii rejestru z adresem Trainer Service. Kontener uruchomiono ponownie przez `docker compose start eureka`..
- **Wpis po zatrzymaniu usługi:** przy `Ctrl+C` klient wyrejestrowuje instancję, ale panel i kopie rejestru innych klientów aktualizują się z opóźnieniem (w naszej próbie ok. 58 s; w tym czasie panel pokazywał ostrzeżenie trybu self-preservation). Przy nagłej awarii wyrejestrowania nie ma — wpis może zostać do wygaśnięcia dzierżawy, a mechanizm self-preservation może wstrzymać jego usunięcie. W tym czasie wywołanie trafia pod nieczynny adres i kończy się 503.
- **Ponowne uruchomienie:** po starcie usługi wywoływanej pierwsze żądania mogą jeszcze dać 503, dopóki klient wywołujący nie odświeży lokalnej kopii rejestru.
- **Sprawdzenie a zapis nie są atomowe:** w przepływach Trainer -> Membership i Booking -> Membership / Class karnet może zostać zawieszony, a zajęcia odwołane między odpowiedzią a zapisem — zdalne sprawdzenie nie blokuje danych innej usługi. W Class -> Trainer termin jest **rezerwowany** w Trainer Service, a nieudany zapis zajęć odwołuje rezerwację (kompensacja).
- **Kompensacja przy całkowitej awarii Trainera:** gdy odpowiedź na rezerwację nie dotrze, a `DELETE` też się nie powiedzie (Trainer niedostępny), rezerwacja mogła zostać w Trainer Service bez zajęć — Class Service zapisuje ostrzeżenie w logu. Ponowienie `POST /classes` z tymi samymi danymi dostaje to samo `class_id` (o ile w międzyczasie nie powstały inne zajęcia), a Trainer odpowiada 200 na identyczną rezerwację. Pełne rozwiązanie wymagałoby kolejki zdarzeń (LAB5).
- **Dane startowe bez rezerwacji:** zajęcia startowe C-001 i C-002 Class Service powstały przed kalendarzem trenera i nie mają rezerwacji w Trainer Service; T-001 ma w danych startowych dostępność tylko 2026-11-16. W scenariuszu dostępność dodano przez API.
- **Cache po stronie usługi docelowej:** `GET /memberships/{id}` i `GET /classes/{id}` są objęte cache Redis z LAB2. Po udanej zmianie statusu wpis jest unieważniany, ale po nieudanym unieważnieniu usługa wywołująca może przez TTL (60 s) dostać stary status.
- **Limit miejsc przy równoczesnych zapisach:** Booking Service liczy zajęte miejsca we własnej bazie w chwili zapisu; dwa równoczesne zapisy na ostatnie miejsce mogą oba dostać `confirmed`. Zmiana `capacity` w Class Service nie przesuwa istniejących zapisów.
- **Brak ponowień i circuit breakera:** zgodnie z zakresem LAB3 każde wywołanie to jedna próba z timeoutem 3 s.

Wykorzystana dokumentacja:

| Źródło (wersja) | Problem | Zastosowanie | Weryfikacja |
|---|---|---|---|
| [py-eureka-client — dokumentacja projektu](https://github.com/keijack/python-eureka-client), [wydanie 0.13.3 na PyPI](https://pypi.org/project/py-eureka-client/0.13.3/) | rejestracja usługi Python w Eurece i wywołanie innej usługi po nazwie, z obsługą 404 w kodzie endpointu | `EurekaClient(..., eureka_context="/eureka", strict_service_error_policy=False)` w `app/eureka.py`; asynchroniczne `start()`/`stop()` w `lifespan`; `do_service(nazwa, ścieżka, return_type="json", timeout=3)` w `membership_client.py` i `trainer_client.py` | panel Eureki pokazuje instancje `UP`; scenariusze 404 i 503 z tabel wyników; testy `test_*_discovery.py` |
| [Lifespan Events — FastAPI](https://fastapi.tiangolo.com/advanced/events/) i [Async Tests — FastAPI](https://fastapi.tiangolo.com/advanced/async-tests/) | uruchomienie i zatrzymanie klienta Eureki razem z aplikacją, po przygotowaniu bazy i Redis z LAB2; testy endpointów `async` z wykonanym lifespan | `storage_lifespan` zagnieżdżony w nowym `lifespan`; w testach `AsyncClient(transport=ASGITransport(app=app))` wewnątrz `app.router.lifespan_context(app)` | `test_eureka_lifecycle.py` w każdej usłudze (`starts == stops == 1`); logi Eureki: rejestracja przy starcie, `Cancelled instance` po `Ctrl+C` |
| [Eureka REST operations — Netflix](https://github.com/Netflix/eureka/wiki/Eureka-REST-operations), [Self Preservation](https://github.com/Netflix/eureka/wiki/Server-Self-Preservation-Mode) | zrozumienie rejestracji, heartbeat, wyrejestrowania i opóźnionego usuwania wpisów | interpretacja obserwacji z sekcji „Wyrejestrowanie” i ograniczeń | panel Eureki: wpis `TRAINER-SERVICE` znikał ok. 58 s po `Ctrl+C`; aktywny tryb self-preservation (ostrzeżenie „EMERGENCY!…”, Renews threshold 6, Renews last min 0); `docker compose stop eureka` nie przerwał wywołań Class -> Trainer |

- **AI:** Claude (Anthropic) — szkic klienta Eureki i mapowania błędów, testów z atrapą, fragmenty dokumentacji. Weryfikacja: uruchomienie testów wszystkich usług, ręczne scenariusze z tabel wyników na prawdziwej Eurece, porównanie kodu z instrukcją LAB3 i dokumentacją `py-eureka-client`, przeczytanie i omówienie kodu.

### Wkład autorów

- **Dominik:** poprawki po LAB2, rejestracja Membership i Trainer w Eurece, przepływ Trainer -> Membership z testami, scenariusze ręczne przepływu Trainer -> Membership.
- **Julia:** rejestracja Class Service w Eurece z testem cyklu życia; przepływ Class -> Trainer; scenariusze ręczne przepływu Class -> Trainer; rejestracja Booking Service w Eurece i przepływy Booking -> Class / Booking -> Membership; scenariusze ręczne przepływów Bookingu; dopisanie Bookingu do `start.ps1` (oraz obejście ostrzeżeń Dockera w PowerShell 5.1); README; po uwadze prowadzącego: rezerwacja terminu trenera przy tworzeniu zajęć, zwalnianie przy odwołaniu i kompensacja w Class Service (17 testów), scenariusz kalendarza na żywo.

**Oznaczenie wersji:** etap LAB3 oznaczony tagiem `lab3` na gałęzi `main`.

## Etap LAB4 — konfiguracja bramki API (API Gateway)

### Autorzy i ciągłość projektu z LAB1–LAB3

- **Wkład:** Dominik — bramka (`gateway/`), trasy, testy integracyjne i scenariusze awarii dla Membership i Trainer, bramka w `start.ps1`; Julia — trasy, testy integracyjne i scenariusze awarii dla Class i Booking (w tym łańcuch bramka → Class → Trainer).
- **Ciągłość:** usługi z LAB1–LAB3 bez zmian w kodzie. Każda osoba ma za bramką dwie własne usługi:
  - Dominik: pierwsza **Membership** (`:8101`, cache Redis z `X-Cache`), druga **Trainer** (`:8102`, przy `POST /sessions` wywołuje Membership przez Eurekę),
  - Julia: pierwsza **Class** (`:8103`, cache Redis z `X-Cache`), druga **Booking** (`:8104`, przy `POST /bookings` wywołuje Class i Membership przez Eurekę).
- **Nowe pliki:** `gateway/` (z `lab4-support`, własne trasy w `application.yml`), `tests/integration/` (`test_gateway_membership_trainer.py`, `test_gateway_class_booking.py`), zmiany w `start.ps1` i `.gitignore`.

### API udostępniane przez bramkę i podział odpowiedzialności

| Metoda i ścieżka klienta (`:8080`) | Trasa (`id`) | `uri` | Ścieżka po `StripPrefix=1` | Właściciel danych i uzasadnienie |
|---|---|---|---|---|
| `GET /api/memberships`, `GET /api/memberships/{id}` | `memberships` | `lb://MEMBERSHIP-SERVICE` | `/memberships`, `/memberships/{id}` | Membership — odczyt karnetu (SQLite, cache Redis) |
| `POST /api/memberships`, `PATCH /api/memberships/{id}/suspend`, `.../resume` | `memberships` | `lb://MEMBERSHIP-SERVICE` | `/memberships`, `/memberships/{id}/suspend`, `.../resume` | Membership — zapis, reguła jednego bieżącego karnetu, unieważnienie cache |
| `/api/trainers`, `/api/trainers/{id}`, `.../{id}/status`, `.../{id}/availability`, `.../{id}/schedule` | `trainers` | `lb://TRAINER-SERVICE` | `/trainers/...` | Trainer — trenerzy, dostępność, kalendarz |
| `/api/sessions`, `/api/sessions/{id}`, `.../{id}/cancel` | `sessions` | `lb://TRAINER-SERVICE` | `/sessions/...` | Trainer — treningi personalne; `POST` = przepływ z LAB3 (Trainer → Membership) |
| `GET /api/classes`, `GET /api/classes/{id}` | `classes` | `lb://CLASS-SERVICE` | `/classes`, `/classes/{id}` | Class — odczyt zajęć (SQLite, cache Redis) |
| `POST /api/classes`, `PATCH /api/classes/{id}/cancel`, `.../finish` | `classes` | `lb://CLASS-SERVICE` | `/classes`, `/classes/{id}/cancel`, `.../finish` | Class — zapis i zmiana statusu, unieważnienie cache; `POST` i `cancel` = przepływ z LAB3 (rezerwacja i zwolnienie terminu w Trainer) |
| `GET /api/classes/{id}/waitlist` | `class-waitlist` | `lb://BOOKING-SERVICE` | `/classes/{id}/waitlist` | Booking — lista oczekujących należy do zapisów, nie do zajęć |
| `GET /api/bookings`, `GET /api/bookings/{id}` | `bookings` | `lb://BOOKING-SERVICE` | `/bookings`, `/bookings/{id}` | Booking — odczyt zapisów (SQLite, cache Redis) |
| `POST /api/bookings`, `PATCH /api/bookings/{id}/cancel`, `.../attend` | `bookings` | `lb://BOOKING-SERVICE` | `/bookings`, `/bookings/{id}/cancel`, `.../attend` | Booking — zapis, limit miejsc i lista oczekujących, unieważnienie cache; `POST` = przepływ z LAB3 (Booking → Class i Booking → Membership) |

- **Tylko wewnątrz usług:** `/health`, `/docs`, `/openapi.json` (techniczne, na porcie usługi) oraz `POST/DELETE /trainers/{id}/reservations` — rezerwację terminu trenera robi tylko Class Service przez Eurekę. Dlatego trasa `trainers` ma jawną listę ścieżek zamiast `/api/trainers/**`.
- **Ścieżka `/classes/{id}/waitlist` jest w Booking Service**, choć zaczyna się od `/classes`. Trasa `classes` ma więc jawną listę (`/api/classes`, `/api/classes/*`, `.../*/cancel`, `.../*/finish`; `*` = jeden segment), a lista oczekujących ma osobną trasę `class-waitlist` do `BOOKING-SERVICE`. Wzorce się nie nakładają, więc wynik nie zależy od kolejności tras. Przy `/api/classes/**` lista oczekujących trafiałaby do Class Service i kończyła się 404.
- **Odpowiedzialność:** bramka tylko dopasowuje ścieżkę, usuwa `/api`, wybiera instancję z rejestru (`lb://`) i dodaje `X-Gateway: lab4` — bez logiki biznesowej, bazy i Redisa. Reguły, dane i cache należą do usług. Trainer wywołuje Membership bezpośrednio (LAB3), nie przez bramkę.
- **Limity czasu:** `connect-timeout: 1000` ms — szybki błąd, gdy usługi nie ma pod adresem z rejestru; `response-timeout: 5s` > 3 s wywołania Trainer → Membership, więc klient dostaje 503 z Trainera, a nie 504 z bramki. Ten zapas nie wystarcza, gdy usługa robi **dwa** wywołania po kolei: Class przy nieudanej rezerwacji wysyła jeszcze `DELETE` (kompensacja), a Booking pyta Class i Membership — w najgorszym razie 2 × 3 s > 5 s i klient dostaje 504 z bramki (zaobserwowane w scenariuszu z zatrzymanym Trainerem poniżej).

```mermaid
flowchart LR
    K["Klient"] -->|"/api/..."| G["API Gateway :8080"]
    G -->|"lb://MEMBERSHIP-SERVICE"| M["Membership :8101"]
    G -->|"lb://TRAINER-SERVICE"| T["Trainer :8102"]
    G -->|"lb://CLASS-SERVICE"| C["Class :8103"]
    G -->|"lb://BOOKING-SERVICE"| B["Booking :8104"]
    T -->|"GET /memberships/{id} (LAB3)"| M
    C -->|"POST / DELETE reservations (LAB3)"| T
    B -->|"GET /classes/{id} (LAB3)"| C
    B -->|"GET /memberships/{id} (LAB3)"| M
    M --> MDB[("app.db")]
    T --> TDB[("trainer.db")]
    C --> CDB[("class.db")]
    B --> BDB[("booking.db")]
    M --> R[("Redis")]
    T --> R
    C --> R
    B --> R
    G -.->|"rejestr"| E["Eureka :8761"]
    M -.-> E
    T -.-> E
    C -.-> E
    B -.-> E
```

### Uruchomienie, weryfikacja i zatrzymanie środowiska

- **Wersje:** Python 3.12+, JDK 21, Maven 3.9.x; bramka: Spring Boot 4.1.1, Spring Cloud 2025.1.3.
- **Kolejność:** Redis → Eureka → usługi → bramka (`:8080`, katalog `gateway`). Wszystko uruchamia `start.ps1` (bramkę, jeśli `mvn` jest w `PATH`). Ręcznie: `mvn spring-boot:run` w `gateway`.
- **Dane testowe:** testy nie kasują baz — tworzą karnety dla losowego `member_id`, blok dostępności T-001 w pierwszym wolnym dniu i nowe zajęcia w tym bloku (testy Class i Booking), więc można je powtarzać.
- **Testy jednostkowe** (w katalogu usługi): `.\.venv\Scripts\python.exe -m pytest -q`
- **Testy integracyjne** (w katalogu głównym, przy działających procesach; oba pliki razem — `20 passed`):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tests\integration\requirements.txt
.\.venv\Scripts\python.exe -m pytest tests\integration -q
```

- **Zatrzymanie:** `Ctrl+C` w oknach bramki i usług, `docker compose down` w `lab3-support`, `docker stop lab2-redis`.

### Wyniki weryfikacji i eksperymentów awarii

| Scenariusz | Żądanie i stan procesów | Oczekiwany wynik | Rzeczywisty status, treść i nagłówki (`X-Gateway`, `X-Cache`) | Wniosek techniczny |
|---|---|---|---|---|
| Odczyt z pierwszej usługi przez bramkę (MISS → HIT) | 2× `GET /api/memberships/M-001` | 200, `X-Gateway: lab4`, `MISS` → `HIT` | 200, `X-Gateway: lab4`; oba odczyty M-001 `HIT` (wpis z wcześniejszego uruchomienia testów, TTL 60 s); przejście `MISS` → `HIT` widać na nowym karnecie M-005 w następnym wierszu | `X-Cache` z usługi przechodzi przez bramkę bez zmian, obok `X-Gateway` dodanego przez bramkę |
| Zapis przez bramkę, unieważnienie cache i ponowny odczyt | nowy karnet, 2× GET, `PATCH .../suspend`, 2× GET | 201; `MISS`, `HIT`; 200 `suspended`; `MISS`, `HIT` | `POST` → 201 `M-005`; GET `MISS`, `HIT`; `PATCH .../suspend` → 200 `suspended`, `suspended_until` 2026-12-14; GET `MISS` (`suspended`), `HIT`; wszystkie z `X-Gateway: lab4` | zapis przez bramkę trafia do Membership, która po commicie usuwa klucz; następny odczyt bierze nowy stan z bazy |
| Błąd walidacji (`422`) i reguły biznesowej (`409`) przez bramkę | `valid_to` przed `valid_from`; drugi karnet `U-100` | 422; 409 `Member already has a current membership`; stan bez zmian | 422 `Value error, valid_to must be after valid_from`; 409 `Member already has a current membership`; oba z `X-Gateway: lab4`; liczba karnetów 5 przed i po | bramka przekazuje kod i treść błędu FastAPI bez zmian; walidacja i reguła są w usłudze |
| Odczyt z drugiej usługi przez bramkę (przepływ z LAB3) | `GET /api/trainers/T-001`; `POST /api/sessions` (nowy karnet, `M-002`) | 200; 201; 409 `... (status 'expired')` | GET T-001 → 200 (`HIT`); blok `A-004` 2026-12-09 → 201; `POST /api/sessions` z nowym `M-006` → 201 `S-005`; z `M-002` → 409 `Membership is not active (status 'expired')`; wszystkie z `X-Gateway: lab4` | Trainer pyta Membership bezpośrednio przez Eurekę; status karnetu w odpowiedzi pochodzi z drugiej usługi |
| Brak zasobu (`404` z usługi) vs brak trasy (`404` z bramki) | `/api/memberships/M-999`; `/not-a-route`; `/api/health`; `POST /api/trainers/T-001/reservations` | 404 z `X-Gateway`; 3× 404 bramki bez `X-Gateway` | M-999 → 404 `{"detail":"Membership not found"}` z `X-Gateway: lab4`; `/not-a-route`, `/api/health`, `POST /api/trainers/T-001/reservations` → 404 w formacie WebFlux (`timestamp`, `path`, `error`) bez `X-Gateway`; w logach Uvicorna tylko M-999 | o źródle 404 mówi treść i nagłówek, nie sam kod; rezerwacje trenera są niedostępne z zewnątrz |
| Zatrzymana druga usługa (wywołująca) | `Ctrl+C` w Trainer | trasa Trainer 500/503; Membership 200 | `GET /api/trainers/T-001`: 500 od 0 do 30 s, 503 `Service Unavailable` po 35 s, oba bez `X-Gateway`; `GET /api/memberships/M-001` → 200; `:8101/health` → 200 | 500 — bramka ma jeszcze stary wpis w kopii rejestru i trafia w zamknięty port; 503 — wpis zniknął, brak instancji. Membership działa dalej |
| Zatrzymana pierwsza usługa (zależność z LAB3) | `Ctrl+C` w Membership | trasa Membership 500/503; `POST /api/sessions` → 503 z Trainera; health Trainer 200 | `GET /api/memberships/M-001` → 500 do 30 s, 503 po 35 s (bez `X-Gateway`); `POST /api/sessions` → 503 `{"detail":"Membership Service is unavailable"}` z `X-Gateway: lab4`; `:8102/health` → 200 | awaria Membership wyłącza jej trasę i endpoint Trainera, który od niej zależy; Trainer oddaje kontrolowane 503 z LAB3, zanim minie limit bramki |
| Ponowne uruchomienie zatrzymanej usługi i odświeżenie rejestru | start usługi, ponawianie co 5 s | 200/201 bez restartu bramki | Trainer: 200 od razu po starcie; Membership: 503 do 30 s, 200 po ok. 35 s, potem `POST /api/sessions` → 201 `S-006` po ok. 1 s; bez restartu bramki | bramka sama odświeża kopię rejestru (ok. 30–35 s); restart bramki nie jest potrzebny |
| Zatrzymany proces `API Gateway` | `Ctrl+C` w bramce | odmowa połączenia na `:8080`; usługi bezpośrednio 200 | `:8080` → brak odpowiedzi HTTP („Nie można połączyć się z serwerem zdalnym”); `:8101/memberships/M-001` i `:8102/trainers/T-001` bezpośrednio → 200 | bramka to pojedynczy punkt wejścia dla klienta, ale nie zatrzymuje usług ani ich wzajemnej komunikacji |

#### Class i Booking

Uruchomienie przez `start.ps1` (Redis, Eureka, cztery usługi, bramka), żądania `curl.exe` przez `:8080`, godziny według zegara lokalnego (nagłówek `date:` podaje GMT, o godzinę mniej). Usługi zatrzymywane `Ctrl+C` w ich oknach.

| Scenariusz | Żądanie i stan procesów | Oczekiwany wynik | Rzeczywisty status, treść i nagłówki (`X-Gateway`, `X-Cache`) | Wniosek techniczny |
|---|---|---|---|---|
| Odczyt z pierwszej usługi (Class) przez bramkę | 2× `GET /api/classes/C-001` | 200, `X-Gateway: lab4`, `MISS` → `HIT` | 200 `MISS`, potem 200 `HIT` (01:30:34–35), oba z `X-Gateway: lab4` | `X-Cache` z Class przechodzi przez bramkę bez zmian |
| Trasa listy oczekujących i odczyt z drugiej usługi (Booking) | `GET /api/classes/C-001/waitlist`; `GET /api/bookings/B-001` | 200 z Booking Service; 200 `MISS` | lista B-002, B-003 z `X-Gateway: lab4`; B-001 200 `MISS`, `X-Gateway: lab4` | ścieżka zaczynająca się od `/api/classes` trafia do Booking dzięki osobnej trasie `class-waitlist` |
| Brak zasobu (`404` z usługi) | `GET /api/classes/C-999`; `GET /api/bookings/B-999` | 404 z `X-Gateway` | 404 `{"detail":"Class not found"}` i `{"detail":"Booking not found"}`, oba z `X-Gateway: lab4` (01:42:14); wpisy 404 w logach Uvicorna | trasa pasuje, brakuje rekordu w bazie usługi |
| Brak trasy (`404` z bramki) | `GET /api/internal-only`; `GET /api/classes/C-001/unknown` | 404 bramki bez `X-Gateway` | 404 w formacie WebFlux (`timestamp`, `path`, `error`, `requestId`), bez `X-Gateway`; brak wpisów w logach Uvicorna | żaden predykat `Path` nie pasuje, żądanie nie opuszcza bramki |
| Zatrzymana druga usługa (Booking) | `Ctrl+C` w Booking; `GET /api/bookings/B-001`, `GET /api/classes/C-001`, `:8103/health` | trasa Booking 500/503; Class 200 | 01:42:52: `/api/bookings/B-001` → 500 (bez `X-Gateway`), `/api/classes/C-001` → 200 `MISS`, `:8103/health` → 200; 01:43:40: `/api/bookings/B-001` → 503 `Service Unavailable` (bez `X-Gateway`), Class → 200 `HIT` | 500 — stary wpis w kopii rejestru bramki, połączenie z zamkniętym portem; 503 — wpis usunięty, brak instancji. Class działa dalej |
| Zatrzymana pierwsza usługa (Class, zależność z LAB3) | `Ctrl+C` w Class (01:50:09); `GET /api/classes/C-001`; `POST /api/bookings` (C-001, M-001); `GET /api/bookings/B-001`; `:8104/health` | trasa Class 503; `POST` → 503 z Booking; odczyt Booking 200 | 01:50:51: `/api/classes/C-001` → 503 bez `X-Gateway`; 01:50:50: `POST /api/bookings` → 503 `{"detail":"Class Service is unavailable"}` z `X-Gateway: lab4`; 01:50:54: `GET /api/bookings/B-001` → 200 `MISS`, `:8104/health` → 200 | awaria Class wyłącza jej trasę i zapis w Booking (kontrolowane 503 z LAB3), ale Booking dalej czyta własne dane |
| Ponowne uruchomienie Class i odświeżenie rejestru | start Class (01:59:03), `GET /api/classes/C-001` co 5 s; potem `POST /api/bookings` (C-001, M-001) | 200 bez restartu bramki; Booking znów widzi Class | 503 od 0 do 46 s, **200 po 51 s** (01:59:54); 02:00:17: `POST /api/bookings` → 409 `Member already has an active booking for this class` z `X-Gateway: lab4` | bramka sama odświeża kopię rejestru (tu ok. 50 s); Booking przeszedł sprawdzenie zajęć i karnetu i doszedł do reguły duplikatu |
| Łańcuch bramka → Class → Trainer: Trainer zatrzymany chwilę wcześniej | `Ctrl+C` w Trainer (02:01:24); po 13 s `POST /api/classes` (T-001, 2027-03-01 10:00–11:00); `GET /api/classes/C-001`; `GET /api/classes` | 503 z Class | 02:01:37: **504 `Gateway Timeout`** w formacie WebFlux, bez `X-Gateway`; w logu Class `Compensation failed: reservation C-007 of trainer T-001 may still exist`; `GET /api/classes/C-001` → 200 `MISS`; na liście zajęć brak nowych zajęć | Class miał jeszcze stary adres Trainera: nieudana rezerwacja i nieudana kompensacja (`DELETE`) trwały razem dłużej niż `response-timeout: 5s`, więc bramka przerwała czekanie. Zajęcia nie powstały; Trainer nie działał, więc rezerwacja C-007 też nie powstała |
| Łańcuch bramka → Class → Trainer: Trainer usunięty z rejestru | Trainer dalej zatrzymany (ok. 6 min); `POST /api/classes` jak wyżej | 503 z Class | 02:08:04: 503 `{"detail":"Trainer Service is unavailable"}` z `X-Gateway: lab4`, od razu | bez instancji w rejestrze Class od razu zgłasza błąd zależności, w limicie bramki |
| Zatrzymany proces `API Gateway` | `Ctrl+C` w bramce; `GET :8080/api/classes/C-001`; bezpośrednio `:8103/classes/C-001`, `:8104/bookings/B-001` | odmowa połączenia; usługi 200 | `curl: (7) Failed to connect to 127.0.0.1:8080 after 0 ms` — brak odpowiedzi HTTP; `:8103` → 200 `MISS`, `:8104` → 200 `MISS` (02:11:15–16), bez `X-Gateway` | bramka to pojedynczy punkt wejścia dla klienta; usługi i ich komunikacja przez Eurekę działają bez niej |

- **Testy integracyjne Class i Booking** (`tests/integration/test_gateway_class_booking.py`, `10 passed`; razem z testami Membership i Trainer `20 passed`): odczyt zajęć z `X-Gateway` i `X-Cache` (`MISS` → `HIT`); `POST /api/bookings` z przepływem LAB3 (limit miejsc z Class, lista oczekujących przez trasę `class-waitlist`, 409 dla `M-002`); odwołanie zajęć z unieważnieniem cache, zwolnieniem terminu trenera i 409 w Booking; anulowanie zapisu z awansem z listy i unieważnieniem cache; 422 i 409 z Class i Booking bez zmiany stanu; 2× 404 z usługi; 3× 404 bramki bez `X-Gateway`.

- **Testy integracyjne** (`tests/integration/test_gateway_membership_trainer.py`, `10 passed`): odczyt Membership z `X-Gateway` i `X-Cache` (`MISS` → `HIT`); odczyt Trainer; `POST /api/sessions` z przepływem LAB3 (201 i 409 dla `M-002`); zapis z unieważnieniem cache; 422 i 409 bez zmiany stanu; 404 z usługi; 4× 404 bramki bez `X-Gateway` (w tym rezerwacje).
- **Ograniczenia:** jedna bramka to pojedynczy punkt awarii; nie ma uwierzytelniania, a porty usług są dalej dostępne bezpośrednio. Po zatrzymaniu usługi bramka przez ok. 30–50 s kieruje ruch pod stary adres (500), a po starcie może potrzebować tyle samo, zanim zobaczy nową instancję (503). `response-timeout: 5s` jest krótszy niż suma limitów w usługach z dwoma wywołaniami po kolei (Class: rezerwacja + kompensacja, Booking: Class + Membership, po 3 s) — wtedy klient dostaje 504 z bramki zamiast kontrolowanego 503, choć usługa kończy obsługę (np. kompensację) poprawnie. Lista oczekujących `/api/classes/{id}/waitlist` jest w Booking Service, więc nowa ścieżka pod `/api/classes` wymaga dopisania jej do właściwej trasy.

### Wykorzystana dokumentacja techniczna (EK_03) i użycie AI

| Źródło i wersja | Problem | Rozwiązanie | Weryfikacja |
|---|---|---|---|
| [Path Route Predicate](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway/request-predicates-factories.html), [StripPrefix](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/gatewayfilter-factories/stripprefix-factory.html) (Spring Cloud Gateway 5.x) | nie udostępniać rezerwacji trenera; usunąć `/api` | lista wzorców z `*` (jeden segment) w trasie `trainers`; `StripPrefix=1` | test 404 dla rezerwacji; `/api/trainers/T-001/schedule` działa |
| [Http timeouts configuration](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/http-timeouts-configuration.html) | błąd zależności z LAB3 ma dojść jako 503 z usługi | `connect-timeout: 1000`, `response-timeout: 5s` | scenariusz „zatrzymana pierwsza usługa”; łańcuch bramka → Class → Trainer (504 przy przekroczeniu limitu) |
| [ReactiveLoadBalancerClientFilter](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/global-filters.html), [Spring Cloud Netflix — Eureka Client](https://docs.spring.io/spring-cloud-netflix/reference/spring-cloud-netflix.html) (Spring Cloud 2025.1.3) | trasy do Class i Booking bez stałych adresów; skąd 500, a skąd 503 po zatrzymaniu usługi | `uri: lb://CLASS-SERVICE`, `lb://BOOKING-SERVICE`; `fetch-registry: true`, `register-with-eureka: false` — bramka korzysta z okresowo odświeżanej kopii rejestru | scenariusze zatrzymania Booking (500 → 503) i ponownego uruchomienia Class (503 → 200 po ok. 50 s, bez restartu bramki) |

- **AI:** Claude (Anthropic) — szkic testów i dokumentacji. Weryfikacja: testy integracyjne na działających usługach (`20 passed`, powtarzalne), ręczne scenariusze przez bramkę z zatrzymywaniem procesów, porównanie z instrukcją i dokumentacją.
## Etap LAB5 — komunikacja asynchroniczna z wykorzystaniem RabbitMQ

### Autorzy i ciągłość projektu z LAB1–LAB4

- **Wkład:** Dominik — zdarzenie `PersonalSessionBooked` (Trainer publikuje, Membership konsumuje), testy, scenariusze awarii, RabbitMQ w `start.ps1`. Julia — zdarzenie `BookingCreated` (Booking publikuje, Class konsumuje), testy jednostkowe i integracyjne, scenariusze awarii dla tej pary.
- **Ciągłość:** SQLite i Redis (LAB2), Eureka i wywołania Trainer → Membership, Booking → Class/Membership (LAB3), bramka i trasy (LAB4) bez zmian. Konsumpcja idzie przez istniejące trasy: `memberships` (`POST /api/memberships/consume-events`) i `classes` (`POST /api/classes/consume-events` pasuje do wzorca `/api/classes/*`).
- **Zmienione pliki (Dominik):** `app/messaging.py` (z `lab5-support`), `requirements.txt` (`pika`), `app/main.py`, `tests/conftest.py` i nowe `tests/test_session_events.py` w Membership i Trainer; `app/db_models.py`, `app/repository.py`, `app/models.py` w Membership; `app/repository.py` w Trainer; `tests/integration/test_rabbitmq_membership_trainer.py`; `start.ps1`.
- **Zmienione pliki (Julia):** `app/messaging.py`, `requirements.txt` (`pika`), `app/main.py`, `app/repository.py`, `tests/conftest.py` i nowe `tests/test_booking_events.py` w Booking i Class; `app/db_models.py`, `app/models.py` w Class; `tests/integration/test_rabbitmq_class_booking.py`.

### Projekt komunikacji asynchronicznej i kontrakt zdarzenia

#### Para 1: Trainer → Membership (`PersonalSessionBooked`)

| Element kontraktu | Wartość we własnym projekcie | Uzasadnienie projektowe |
|---|---|---|
| Usługa publikująca (Producent) | Trainer Service (`TRAINER-SERVICE`, `:8102`) | to Trainer zapisuje sesję i wie, że trening został umówiony |
| Operacja wyzwalająca publikację | `POST /sessions` (przez bramkę `POST /api/sessions`) po commicie | zdarzenie opisuje fakt, który już nastąpił |
| Nazwa zdarzenia domenowego (`event_type`) | `PersonalSessionBooked` | nazwa w czasie przeszłym — fakt, nie polecenie |
| Nazwa exchange i typ (`topic` / `direct`) | `pawoom.events`, `topic`, `durable=True` | wspólny wymiennik; `topic` pozwala dodać kolejne zdarzenia (`session.*`) bez zmian u producenta |
| Klucz routingu (`routing_key`) | `session.booked` | kategoria `session` + typ `booked` |
| Nazwa kolejki (`queue`) | `membership.session-events`, `durable=True` | kolejka należy do konsumenta; deklaruje ją i wiąże Membership przy starcie |
| Usługa odbierająca (Konsument) | Membership Service (`:8101`), `POST /memberships/consume-events` | właściciel karnetu i jego licznika |
| Skutek biznesowy po odebraniu zdarzenia | `sessions_booked += 1` na karnecie, zapis `event_id` w tabeli `processed_events`, `DEL` klucza karnetu w Redis | recepcja widzi przy karnecie, ile treningów personalnych umówiono |

```json
{"event_id": "evt-3f9a1c2b7d10", "event_type": "PersonalSessionBooked", "session_id": "S-005",
 "trainer_id": "T-001", "membership_id": "M-006", "starts_at": "2026-12-09T09:00:00",
 "ends_at": "2026-12-09T10:00:00", "occurred_at": "2026-12-08T21:10:44.208000+00:00"}
```

- **Sync vs async:** sprawdzenie karnetu przy `POST /sessions` zostaje synchroniczne (LAB3), bo od odpowiedzi zależy, czy sesja w ogóle powstanie. Aktualizacja licznika w Membership to skutek już podjętej decyzji — nie musi blokować klienta ani wymagać działania Membership w tej samej chwili, więc idzie zdarzeniem.
- **Kolejność w producencie:** walidacja Pydantic (422) → karnet w Membership (404/409/503) → reguły kalendarza i commit w SQLite (409) → `publish`. Odrzucona operacja nie publikuje niczego. Gdy publikacja się nie uda (`BrokerUnavailableError`), sesja jest usuwana (kompensacja) i klient dostaje 503 — publikacja jest warunkiem przyjęcia żądania. Ryzyko: awaria procesu dokładnie między commitem a publikacją zostawi sesję bez zdarzenia; produkcyjnie rozwiązuje to *Transactional Outbox*.
- **Idempotentność:** w jednej transakcji SQLite konsument sprawdza `event_id` w `processed_events`, zwiększa licznik i zapisuje `event_id` (klucz główny). Duplikat jest potwierdzany (ACK) bez zmiany stanu. `DEL` w Redis dopiero po commicie.
- **Odbiór:** `auto_ack=False`; `basic_ack` po zapisie w bazie. Błąd zapisu → `basic_nack(requeue=True)`, wiadomość wraca do kolejki, endpoint zwraca 500. Wiadomość bez `event_id`/`membership_id` albo dla nieistniejącego karnetu jest potwierdzana i pomijana z wpisem w logu (ponowienie nic by nie zmieniło, a zablokowałaby kolejkę); nie-JSON → `basic_nack(requeue=False)`. Konsument czyta tylko potrzebne pola (*tolerant reader*).
- **Saga — choreografia:** Trainer nie wie, kto słucha `session.booked`; Membership reaguje sam, bez koordynatora. (Rezerwacja terminu trenera przez Class z kompensacją `DELETE` z LAB3 to z kolei krok orkiestrowany przez Class Service.)

```mermaid
flowchart LR
    K["Klient"] -->|"POST /api/sessions"| G["API Gateway :8080"]
    G -->|"lb://TRAINER-SERVICE"| T["Trainer :8102"]
    T -->|"krok 1: GET /memberships/id (sync, LAB3)"| M["Membership :8101"]
    T -->|"krok 2: commit"| TDB[("trainer.db")]
    T -->|"krok 3: publish session.booked"| X["Exchange pawoom.events (topic)"]
    X -->|"binding session.booked"| Q["Queue membership.session-events"]
    K -->|"POST /api/memberships/consume-events"| G
    G -->|"lb://MEMBERSHIP-SERVICE"| M
    Q -->|"basic_get + ACK"| M
    M -->|"sessions_booked + processed_events"| MDB[("app.db")]
    M -->|"DEL klucza karnetu"| R[("Redis")]
```

#### Para 2: Booking → Class (`BookingCreated`)

| Element kontraktu | Wartość we własnym projekcie | Uzasadnienie projektowe |
|---|---|---|
| Usługa publikująca (Producent) | Booking Service (`BOOKING-SERVICE`, `:8104`) | to Booking zapisuje rezerwację i jako jedyny wie, że zapis na zajęcia został przyjęty |
| Operacja wyzwalająca publikację | `POST /bookings` (przez bramkę `POST /api/bookings`) po commicie | zdarzenie opisuje fakt, który już nastąpił (`confirmed` albo `waitlisted`) |
| Nazwa zdarzenia domenowego (`event_type`) | `BookingCreated` | nazwa w czasie przeszłym — fakt, nie polecenie |
| Nazwa exchange i typ (`topic` / `direct`) | `pawoom.events`, `topic`, `durable=True` | ten sam wspólny wymiennik co para 1; `topic` pozwala dodać np. `booking.cancelled` bez zmian w konfiguracji |
| Klucz routingu (`routing_key`) | `booking.created` | kategoria `booking` + typ `created` |
| Nazwa kolejki (`queue`) | `class.booking-events`, `durable=True` | kolejka należy do konsumenta; deklaruje ją i wiąże Class przy starcie (i przy każdej konsumpcji) |
| Usługa odbierająca (Konsument) | Class Service (`:8103`), `POST /classes/consume-events` | właściciel zajęć i ich danych prezentowanych klientom |
| Skutek biznesowy po odebraniu zdarzenia | `bookings_count += 1` na zajęciach, zapis `event_id` w tabeli `processed_events`, `DEL` klucza zajęć w Redis | przy zajęciach widać, ile zapisów przyjęto (z listą oczekujących), bez odpytywania Booking przy każdym odczycie |

Przykład wiadomości z weryfikacji (rezerwacja `B-013` na zajęcia `C-016`):

```json
{"event_id": "evt-38d14da32780", "event_type": "BookingCreated", "booking_id": "B-013",
 "class_id": "C-016", "membership_id": "M-016", "status": "confirmed",
 "occurred_at": "2026-12-10T20:33:44+00:00"}
```

- **Sync vs async:** sprawdzenie zajęć (Class) i karnetu (Membership) przy `POST /bookings` zostaje synchroniczne (LAB3) — od odpowiedzi zależy, czy rezerwacja powstanie (`404`/`409`) i z jakim statusem (`confirmed`/`waitlisted`). Zwiększenie licznika zapisów w Class to skutek już podjętej decyzji, więc nie musi blokować klienta — idzie zdarzeniem.
- **Kolejność w producencie:** walidacja Pydantic (422) → zajęcia w Class i karnet w Membership (404/409/502/503) → reguła duplikatu i commit w SQLite (409) → `publish`. Odrzucona operacja nie publikuje niczego (brak nagłówka `X-Event-Id`). Gdy publikacja się nie uda (`BrokerUnavailableError`), rezerwacja jest usuwana (`delete_booking`, kompensacja) i klient dostaje 503 — może bezpiecznie ponowić żądanie. Ryzyko jak w parze 1: awaria procesu między commitem a publikacją → produkcyjnie *Transactional Outbox*.
- **Idempotentność:** jedna transakcja SQLite w Class: sprawdzenie `event_id` w `processed_events` → `bookings_count += 1` → zapis `event_id` (klucz główny; równoległy duplikat kończy się `IntegrityError` i jest traktowany jak już przetworzony). Duplikat jest potwierdzany (ACK) bez zmiany stanu, `DEL` klucza zajęć w Redis tylko po zastosowanym zdarzeniu.
- **Odbiór:** `basic_get(auto_ack=False)`, `basic_ack` po commicie. Błąd zapisu → `basic_nack(requeue=True)`, endpoint zwraca 500, wiadomość czeka na ponowienie. Wiadomość bez `event_id`/`class_id` albo dla nieistniejących zajęć jest potwierdzana i pomijana z wpisem w logu; nie-JSON → `basic_nack(requeue=False)`. *Tolerant reader* — nieznane pola są ignorowane, więc producent może dodawać pola bez łamania konsumenta.
- **Saga — choreografia:** Booking nie wie, kto słucha `booking.created`; Class reaguje samodzielnie. Ograniczenie: nie ma jeszcze zdarzenia `BookingCancelled`, więc anulowanie rezerwacji nie zmniejsza `bookings_count` (licznik pokazuje przyjęte zapisy).
- **Migracja:** baza Class z LAB4 dostaje kolumnę `bookings_count` (domyślnie 0) i tabelę `processed_events` przy starcie (`upgrade_schema`), bez kasowania danych.

```mermaid
flowchart LR
    K["Klient"] -->|"POST /api/bookings"| G["API Gateway :8080"]
    G -->|"lb://BOOKING-SERVICE"| B["Booking :8104"]
    B -->|"krok 1: GET /classes/id i /memberships/id (sync, LAB3)"| C["Class :8103"]
    B -->|"krok 2: commit"| BDB[("booking.db")]
    B -->|"krok 3: publish booking.created"| X["Exchange pawoom.events (topic)"]
    X -->|"binding booking.created"| Q["Queue class.booking-events"]
    K -->|"POST /api/classes/consume-events"| G
    G -->|"lb://CLASS-SERVICE"| C
    Q -->|"basic_get + ACK"| C
    C -->|"bookings_count + processed_events"| CDB[("class.db")]
    C -->|"DEL klucza zajęć"| R[("Redis")]
```

### Uruchomienie, konfiguracja i zatrzymanie środowiska

- **Wersje:** Python 3.12+, `pika>=1.3,<2.0`, RabbitMQ `rabbitmq:3.13-management-alpine` (kontener `lab5-rabbitmq`).
- **Zmienne:** `RABBITMQ_URL=amqp://guest:guest@127.0.0.1:5672/%2F` (domyślna), reszta jak w LAB2–LAB4. Porty: `5672` (AMQP), `15672` (panel, `guest`/`guest`).
- **Start:** `start.ps1` uruchamia kolejno Redis, RabbitMQ (czeka, aż broker odpowiada), Eurekę, usługi i bramkę, a w każdej usłudze doinstalowuje zależności (`pika`). Konsumenci (Membership, Class) muszą wystartować przed pierwszą publikacją — wiążą swoje kolejki; wiadomość wysłana na wymiennik bez powiązanej kolejki przepada. Bazy z LAB4 dostają nowe kolumny przy starcie (`sessions_booked` w Membership, `bookings_count` w Class — `upgrade_schema`), bez kasowania danych.
- **Testy jednostkowe** (w katalogu usługi, `InMemoryEventBroker`, bez RabbitMQ): `.\.venv\Scripts\python.exe -m pytest -q`
- **Testy integracyjne** (katalog główny, wszystko uruchomione): `.\.venv\Scripts\python.exe -m pytest tests\integration -q`
- **Zatrzymanie:** `Ctrl+C` w oknach, `docker stop lab5-rabbitmq lab2-redis`, `docker compose down` w `lab3-support`.

### Wyniki weryfikacji i eksperymentów awarii

#### Para 1: Trainer → Membership

| Scenariusz | Stan początkowy i działanie | Oczekiwany wynik | Rzeczywisty status HTTP, stan kolejki RabbitMQ i stan danych | Wniosek techniczny |
|---|---|---|---|---|
| Publikacja zdarzenia po poprawnym zapisie (przez API Gateway `:8080`) | `POST /api/sessions` z aktywnym karnetem | 201, `X-Event-Id`; kolejka `Ready: 1`; `sessions_booked` jeszcze 0 | nowy karnet M-007 w cache (`MISS`, `HIT`); `POST /api/sessions` → 201 `S-008`, `X-Event-Id: evt-dd630beaafc5`, `X-Gateway: lab4`; kolejka `Ready: 1`; `GET` karnetu → `HIT`, `sessions_booked: 0` | klient dostaje odpowiedź od razu, nie czekając na Membership; do konsumpcji karnet pokazuje stary stan (spójność ostateczna) |
| Odbieranie i przetwarzanie wiadomości z kolejki, `ACK`, aktualizacja stanu i unieważnienie cache Redis | karnet w cache (`HIT`); `POST /api/memberships/consume-events` | `consumed_messages: 1`; `Ready: 0`; GET → `MISS`, `sessions_booked: 1`, potem `HIT` | `consume-events` → 200 `consumed_messages: 1`; `GET` → `MISS`, `sessions_booked: 1`, kolejny → `HIT`; kolejka pusta (panel odświeża statystyki co ok. 5 s, więc chwilę jeszcze pokazywał `Ready: 1`) | ACK dopiero po commicie; `DEL` klucza po zapisie sprawia, że następny odczyt bierze nowy stan z bazy |
| Idempotentność — ponowne dostarczenie tego samego `event_id` | 2× publikacja tej samej wiadomości przez panel RabbitMQ | `consumed_messages: 2`, `unique_events_processed` +1, licznik +1 | 2× publikacja przez API panelu (`{"routed":true}`), kolejka `Ready: 2`; `consume-events` → `consumed_messages: 2`, `unique_events_processed` 3 → 4; `sessions_booked` 1 → 2 | obie wiadomości potwierdzone i usunięte z kolejki, skutek zastosowany raz (`event_id` w `processed_events`) |
| Odrzucenie operacji przez walidację (`422`) lub regułę biznesową (`409`) — brak publikacji zdarzenia | `M-002` (`expired`), sesja 15 min, poza blokiem | 409, 422, 409; `Ready: 0` | `M-002` → 409 `Membership is not active (status 'expired')`; 15 min → 422 `session must last from 30 to 120 minutes`; poza blokiem → 409 `Session is outside trainer availability`; kolejka `Ready: 0` | publikacja jest po walidacji, sprawdzeniu karnetu i commicie, więc odrzucone żądanie niczego nie wysyła |
| Zatrzymany konsument podczas publikacji — buforowanie w kolejce i późniejsze przetworzenie | `Ctrl+C` w Membership; publikacja przez panel; restart; konsumpcja | `POST /api/sessions` → 503 (sync); wiadomość `Ready: 1`; po restarcie przetworzona, `Ready: 0` | `Ctrl+C` w Membership; `POST /api/sessions` → 201 `S-009` (Membership jeszcze się zamykał, gdy przyszło żądanie) + publikacja przez panel → kolejka `Ready: 2` przy wyłączonym konsumencie; po restarcie `consume-events` przez bramkę 503 przez ok. 15 s (odświeżenie rejestru), potem 200 `consumed_messages: 2`; `Ready: 0`; `sessions_booked` 2 → 4 | wiadomości czekają w trwałej kolejce i nic nie ginie; w odróżnieniu od wywołania synchronicznego (LAB3: 503) awaria konsumenta nie blokuje producenta |
| Zatrzymany broker RabbitMQ podczas próby publikacji lub odbierania i przetwarzania | `docker stop lab5-rabbitmq`; `POST /api/sessions`; konsumpcja; `docker start` | 503 i 503; liczba sesji bez zmian; po starcie znów 201 i 200 | `docker stop lab5-rabbitmq`: `POST /api/sessions` (11:00–12:00) → 503 `RabbitMQ broker is unavailable` z `X-Gateway`, liczba sesji 9 przed i po; `consume-events` → 503; `docker start` → po ok. 15–20 s to samo żądanie → 201 `S-010`, `X-Event-Id: evt-457d093f96a1`; konsumpcja 200; `GET` → `MISS`, `sessions_booked: 5` | brak brokera to kontrolowane 503 bez częściowego stanu: sesja bez zdarzenia jest usuwana (kompensacja), a broker po starcie potrzebuje chwili, zanim przyjmie połączenia |

#### Para 2: Booking → Class

Wszystkie żądania przez bramkę `:8080` (odpowiedzi z `X-Gateway: lab4`), na nowych zajęciach `C-016` (T-001, 26.12, pojemność 5) i nowych karnetach `open`. Stan kolejki `class.booking-events` odczytywany z API panelu po ok. 6 s (panel odświeża statystyki co 5 s).

| Scenariusz | Stan początkowy i działanie | Oczekiwany wynik | Rzeczywisty status HTTP, stan kolejki RabbitMQ i stan danych | Wniosek techniczny |
|---|---|---|---|---|
| Publikacja zdarzenia po poprawnym zapisie (przez API Gateway `:8080`) | zajęcia w cache; `POST /api/bookings` z aktywnym karnetem | 201, `X-Event-Id`; kolejka `Ready: 1`; `bookings_count` jeszcze 0 | `GET /api/classes/C-016` → `MISS`, potem `HIT`, `bookings_count: 0`; `POST /api/bookings` (`M-016`) → 201 `B-013` `confirmed`, `X-Event-Id: evt-38d14da32780`; kolejka `Ready: 1`; `GET` → `HIT`, `bookings_count: 0` | klient dostaje odpowiedź od razu; do konsumpcji Class pokazuje stary stan (spójność ostateczna) |
| Odbieranie i przetwarzanie wiadomości z kolejki, `ACK`, aktualizacja stanu i unieważnienie cache Redis | `POST /api/classes/consume-events` | `consumed_messages: 1`; `Ready: 0`; GET → `MISS`, `bookings_count: 1`, potem `HIT` | 200 `consumed_messages: 1`, `unique_events_processed: 9`; kolejka `Ready: 0`; `GET` → `MISS`, `bookings_count: 1`; kolejny → `HIT` | ACK po commicie; `DEL` klucza zajęć po zapisie, więc następny odczyt bierze nowy stan z bazy |
| Idempotentność — ponowne dostarczenie tego samego `event_id` | 2× „Publish message” w panelu na kolejkę `class.booking-events` (`evt-duplikat-001`, `C-016`, persistent) | `consumed_messages: 2`, `unique_events_processed` +1, licznik +1 | kolejka `Ready: 2`; `consume-events` → 200 `consumed_messages: 2`, `unique_events_processed` 9 → 10; kolejka `Ready: 0`; `bookings_count` 1 → 2 | obie kopie potwierdzone (ACK) i usunięte, skutek zastosowany raz — `event_id` w `processed_events` |
| Odrzucenie operacji przez walidację (`422`) lub regułę biznesową (`409`) — brak publikacji zdarzenia | ponowna rezerwacja tym samym karnetem; karnet `M-002` (`expired`); `class_id: X-1` | 409, 409, 422; brak `X-Event-Id`; `Ready: 0` | 409 `Member already has an active booking for this class`; 409 `Membership is not active (status 'expired')`; 422 `String should match pattern '^C-\d{3,}$'`; żadna odpowiedź bez `X-Event-Id`; kolejka `Ready: 0`; `bookings_count: 2` bez zmian | publikacja jest dopiero po walidacji, regułach i commicie — odrzucone żądanie niczego nie wysyła |
| Zatrzymany konsument podczas publikacji — buforowanie w kolejce i późniejsze przetworzenie | `POST /api/bookings`; `Ctrl+C` w Class; odczyt kolejki; restart Class; konsumpcja | wiadomość `Ready: 1` przy wyłączonym konsumencie; po restarcie przetworzona, `Ready: 0` | `POST` → 201 `B-014`, `X-Event-Id: evt-7a90e191c69e`; po `Ctrl+C` w Class dwukrotnie `Ready: 1` (panel: stała linia na 1, `Consumers (0)`); restart `uvicorn`; `POST :8103/classes/consume-events` (bezpośrednio, zanim bramka odświeży rejestr) → 200 `consumed_messages: 1`, `unique_events_processed: 11`; `Ready: 0`; `GET` przez bramkę → `MISS`, `bookings_count: 3` | wiadomość czeka w trwałej kolejce i nie ginie; Booking nie zauważa awarii konsumenta (luźne powiązanie w czasie). Publikacja w czasie, gdy Class już nie działa, nie jest możliwa przez Booking, bo Booking sprawdza zajęcia synchronicznie (LAB3) |
| Zatrzymany broker RabbitMQ podczas próby publikacji lub odbierania i przetwarzania | `docker stop lab5-rabbitmq`; `POST /api/bookings`; konsumpcja; `docker start` | 503 i 503; liczba rezerwacji bez zmian; po starcie znów 201 i 200 | liczba rezerwacji 14; `POST /api/bookings` (`M-018`) → 503 `RabbitMQ broker is unavailable`, bez `X-Event-Id`; `consume-events` → 503; liczba rezerwacji nadal 14; `GET /api/classes/C-016` → 200 `HIT`, `bookings_count: 3` (odczyt działa bez brokera); `docker start` + 15 s: `consume-events` jeszcze 503 (broker się uruchamiał), to samo `POST` → 201 `B-015`, `X-Event-Id: evt-f3bc9260f1ca`; `Ready: 1`; konsumpcja → 200 `consumed_messages: 1`, `unique_events_processed: 12`; `GET` → `MISS`, `bookings_count: 4` | brak brokera to kontrolowane 503 bez częściowego stanu: rezerwacja bez zdarzenia jest usuwana (kompensacja), więc ponowienie tym samym karnetem przechodzi; broker po starcie potrzebuje kilkunastu sekund |

- **Testy automatyczne — para 1:** Trainer `tests/test_session_events.py` (6) — publikacja po commicie z `routing_key`, polami i `X-Event-Id`; unikalne `event_id`; brak publikacji przy 404/409/422 i przy niedostępnym Membership; broker niedostępny → 503 i sesja usunięta; inne endpointy nie publikują. Membership `tests/test_session_events.py` (9) — kolejka wiązana przy starcie; konsumpcja zmienia licznik i unieważnia cache (`MISS` → `HIT`); duplikat `event_id` stosowany raz; nieznane pola ignorowane; złe zdarzenia potwierdzane bez zmian; broker niedostępny → 503 i wiadomość czeka; błąd zapisu → 500 i wiadomość wraca do kolejki; `event_id` pamiętane po restarcie; stara baza dostaje nową kolumnę. Integracyjne: `tests/integration/test_rabbitmq_membership_trainer.py` (2). Wyniki: Membership `33 passed`, Trainer `67 passed`.
- **Testy automatyczne — para 2:** Booking `tests/test_booking_events.py` (6) — publikacja po commicie (`routing_key`, pola, `X-Event-Id`); status `waitlisted` w zdarzeniu i unikalne `event_id`; brak publikacji przy 422/404/409 (zajęcia odwołane, karnet `gym_only`, duplikat); niedostępny Class → 503 bez publikacji; broker niedostępny → 503, rezerwacja usunięta, ponowienie → 201; inne endpointy nie publikują. Class `tests/test_booking_events.py` (9) — kolejka wiązana przy starcie; konsumpcja zmienia `bookings_count` i unieważnia cache (`MISS` → `HIT`); duplikat stosowany raz; nieznane pola ignorowane; złe zdarzenia potwierdzane bez zmian; broker niedostępny → 503 i wiadomość czeka; błąd przetwarzania → 500 i wiadomość wraca do kolejki; `event_id` pamiętane po restarcie; baza z LAB4 dostaje kolumnę `bookings_count`. Integracyjne: `tests/integration/test_rabbitmq_class_booking.py` (2) — pełny przepływ przez bramkę oraz brak zmian w Class po odrzuconych rezerwacjach. Wyniki: Booking `52 passed`, Class `48 passed`, wszystkie testy integracyjne (LAB4 + LAB5) `24 passed`.
- **Spójność ostateczna:** między `POST` a konsumpcją Membership pokazuje starą liczbę treningów, a Class starą liczbę zapisów; konsumpcja jest wyzwalana endpointem, więc opóźnienie zależy od jego wywołania.

### Wykorzystana dokumentacja techniczna (EK_03) i użycie AI

| Źródło oficjalnej dokumentacji i wersja | Rozwiązywany problem | Zastosowane rozwiązanie w kodzie/konfiguracji | Sposób weryfikacji działania |
|---|---|---|---|
| [RabbitMQ — Consumer Acknowledgements and Publisher Confirms](https://www.rabbitmq.com/docs/confirms) (RabbitMQ 3.13) | wiadomość nie może zniknąć, zanim Membership zapisze zmianę w bazie | `basic_get(auto_ack=False)`, `basic_ack` po commicie, `basic_nack(requeue=True)` przy błędzie zapisu; idempotentność po `event_id` (at-least-once) | testy: błąd zapisu → wiadomość w kolejce; duplikat → licznik +1; scenariusz duplikatu w panelu |
| [RabbitMQ Tutorials — Routing / Topics (Python, pika)](https://www.rabbitmq.com/tutorials/tutorial-five-python) i [Queues — durability](https://www.rabbitmq.com/docs/queues#durability) | producent nie powinien znać kolejki odbiorcy; wiadomości mają przetrwać wyłączenie konsumenta | wymiennik `topic` `pawoom.events`, `queue_bind(..., routing_key="session.booked")`, `durable=True`, `delivery_mode=Persistent` | scenariusz „zatrzymany konsument”: wiadomość `Ready: 1` do czasu konsumpcji |
| [RabbitMQ — Reliability Guide](https://www.rabbitmq.com/docs/reliability) (RabbitMQ 3.13) | co się dzieje z rezerwacją, gdy broker jest niedostępny w chwili publikacji, i jak obsłużyć ponowne dostarczenie | publikacja po commicie, przy `BrokerUnavailableError` kompensacja `delete_booking` i 503; konsument Class idempotentny (`processed_events`), bo dostarczenie jest „co najmniej raz” | scenariusz „zatrzymany broker”: 503, liczba rezerwacji 14 przed i po, po `docker start` 201; scenariusz duplikatu: `bookings_count` +1 |
| [FastAPI — Lifespan Events](https://fastapi.tiangolo.com/advanced/events/) (FastAPI ≥ 0.115, wersja z `requirements.txt`) | kolejka Class musi istnieć i być powiązana z wymiennikiem, zanim Booking opublikuje pierwsze zdarzenie; połączenie z brokerem trzeba zamknąć przy wyłączaniu | w `lifespan` Class: `create_all` + `upgrade_schema`, `bind_queue("class.booking-events", "booking.created")` (przy braku brokera tylko ostrzeżenie w logu), `broker.close()` przy zamknięciu | test „kolejka wiązana przy starcie”; po restarcie Class w panelu kolejka `class.booking-events` z bindingiem `booking.created` |

- **AI:** Claude (Anthropic) — szkic producentów, konsumentów i testów oraz fragmentów dokumentacji. Kod przejrzany, uruchomiony i zweryfikowany przez autorów: testy jednostkowe i integracyjne oraz scenariusze na żywo z panelem RabbitMQ opisane wyżej.

## Etap LAB6 — konteneryzacja systemu mikrousługowego (Docker / Docker Compose)

### Autorzy i kompletność systemu z LAB1–LAB6

- **Autorzy i wkład:**
  - **Julia** — usługi **Class** (`class-service`) i **Booking** (`booking-service`): ich `Dockerfile`, `.dockerignore` i bloki w `compose.yaml`; wspólna baza konteneryzacji: Eureka w repozytorium (`eureka-server/` z `Dockerfile`), `gateway/Dockerfile`, szkielet `compose.yaml` (Eureka, Redis, RabbitMQ z healthcheckami, bramka, wolumeny); przeprowadzenie scenariuszy 1–6 na pełnym systemie i sekcja LAB6 w README.
  - **Dominik** — usługi **Membership** (`membership-service`) i **Trainer** (`trainer-service`): ich `Dockerfile`, `.dockerignore` i bloki w `compose.yaml` (wolumeny `membership_data`, `trainer_data`, zależności bramki).
  - Każda osoba ma w projekcie co najmniej dwie własne mikrousługi domenowe (tabela na początku README); Eureka, bramka, Redis i RabbitMQ to infrastruktura wspólna.
- **Skonteneryzowane komponenty:** `eureka` (LAB3), `redis` (LAB2), `rabbitmq` (LAB5), `membership-service`, `trainer-service`, `class-service`, `booking-service` (LAB1–LAB5), `api-gateway` (LAB4) — razem 8 kontenerów z jednego `compose.yaml`.
- **Dodane pliki:** `compose.yaml` (katalog główny); `Dockerfile` + `.dockerignore` w `membership-service/`, `trainer-service/`, `class-service/`, `booking-service/`, `gateway/`; `eureka-server/` (kod z `lab3-support` + `Dockerfile` + `.dockerignore`); `target/` w `.gitignore`. **Kod usług bez zmian** — adresy Eureki, Redisa, RabbitMQ, bazy i nazwa instancji już w LAB2–LAB5 były czytane ze zmiennych środowiskowych (`EUREKA_SERVER_URL`, `REDIS_URL`, `RABBITMQ_URL`, `DATABASE_URL`, `INSTANCE_HOST`), a bramka z `SERVER_ADDRESS` i `GATEWAY_EUREKA_URL`.

| Etap | Element systemu | Sposób uruchomienia w LAB1–LAB5 | Sposób uruchomienia i konfiguracji w LAB6 |
|---|---|---|---|
| LAB1 | 4 usługi FastAPI | `uvicorn` w osobnych oknach (`start.ps1`), `127.0.0.1:810x` | obraz `python:3.12-slim`, `--host 0.0.0.0`, port z `SERVICE_PORT`, tylko `expose` |
| LAB2 | SQLite + Redis | pliki `*.db` w katalogu usługi, Redis `docker run lab2-redis` | baza `sqlite:////data/<nazwa>.db` na nazwanym wolumenie, kontener `redis` (`redis://redis:6379/0`) |
| LAB3 | Eureka + wywołania usługa–usługa | `docker compose` z pakietu `lab3-support` obok repo | `eureka-server/` w repo, kontener `eureka`, usługi rejestrują się pod nazwą usługi Compose (`INSTANCE_HOST`) |
| LAB4 | Spring Cloud Gateway | `mvn spring-boot:run` na hoście (JDK 21 + Maven) | wieloetapowy `gateway/Dockerfile` (Maven → JRE), jedyny port aplikacji na hoście `127.0.0.1:8080` |
| LAB5 | RabbitMQ | `docker run lab5-rabbitmq` | kontener `rabbitmq` z wolumenem `rabbitmq_data`, `amqp://guest:guest@rabbitmq:5672/%2F` |

### Architektura kontenerowa, sieć i wolumeny

| Usługa w `compose.yaml` | Obraz / `Dockerfile` | Port wewnętrzny (`expose`) | Port opublikowany na hoście (`ports`) | Zmienne środowiskowe i zależności (`depends_on` / `volumes`) |
|---|---|---|---|---|
| `eureka` | `./eureka-server/Dockerfile` (Maven → `eclipse-temurin:21-jre-alpine`) | `8761` | `127.0.0.1:8761:8761` (panel) | healthcheck `wget /eureka/apps` |
| `redis` | `redis:7-alpine` | `6379` | Brak (sieć wewnętrzna) | healthcheck `redis-cli ping` |
| `rabbitmq` | `rabbitmq:3.13-management-alpine` | `5672` | `127.0.0.1:15672:15672` (panel) | `RABBITMQ_DEFAULT_USER/PASS=guest`, `hostname: rabbitmq`, wolumen `rabbitmq_data:/var/lib/rabbitmq`, healthcheck `rabbitmq-diagnostics check_port_connectivity` |
| `membership-service` (Dominik) | `./membership-service/Dockerfile` (`python:3.12-slim`) | `8101` | Brak (sieć wewnętrzna) | `SERVICE_NAME=MEMBERSHIP-SERVICE`, `INSTANCE_HOST=membership-service`, `DATABASE_URL=sqlite:////data/app.db`, `REDIS_URL`, `EUREKA_SERVER_URL`, `RABBITMQ_URL`; wolumen `membership_data:/data`; `depends_on` eureka/redis/rabbitmq `service_healthy` |
| `trainer-service` (Dominik) | `./trainer-service/Dockerfile` | `8102` | Brak (sieć wewnętrzna) | jak wyżej, `TRAINER-SERVICE`, `sqlite:////data/trainer.db`, wolumen `trainer_data:/data` |
| `class-service` (Julia) | `./class-service/Dockerfile` | `8103` | Brak (sieć wewnętrzna) | jak wyżej, `CLASS-SERVICE`, `INSTANCE_HOST=class-service`, `sqlite:////data/class.db`, wolumen `class_data:/data` |
| `booking-service` (Julia) | `./booking-service/Dockerfile` | `8104` | Brak (sieć wewnętrzna) | jak wyżej, `BOOKING-SERVICE`, `INSTANCE_HOST=booking-service`, `sqlite:////data/booking.db`, wolumen `booking_data:/data` |
| `api-gateway` | `./gateway/Dockerfile` (Maven → `eclipse-temurin:21-jre-alpine`) | `8080` | `127.0.0.1:8080:8080` | `SERVER_ADDRESS=0.0.0.0`, `GATEWAY_EUREKA_URL=http://eureka:8761/eureka/`; `depends_on` eureka `service_healthy` + 4 usługi `service_started` |

Wspólne ustawienia usług Pythona (`restart: unless-stopped`, adresy infrastruktury, `depends_on`) są w jednym bloku `x-python-service` i dołączane kotwicą YAML (`<<: *python-service`), żeby nie powtarzać ich czterokrotnie.

- **`127.0.0.1` a nazwy DNS w sieci Compose:** w kontenerze `127.0.0.1` oznacza ten sam kontener, a nie komputer ani inne usługi. Compose tworzy wspólną sieć, w której każda usługa jest osiągalna pod swoją nazwą (`eureka`, `redis`, `rabbitmq`, `class-service`…). Dlatego usługi dostają `EUREKA_SERVER_URL=http://eureka:8761`, `REDIS_URL=redis://redis:6379/0` itd., a rejestrują się w Eurece z `INSTANCE_HOST=<nazwa usługi>` — bramka i inne usługi łączą się z adresem z rejestru (`class-service:8103`), który Docker zamienia na IP kontenera. Z `localhost` w rejestrze bramka łączyłaby się sama ze sobą.
- **Dlaczego `0.0.0.0` i co jest ukryte:** proces nasłuchujący na `127.0.0.1` przyjmuje tylko połączenia z wnętrza własnego kontenera, więc bramka (inny kontener) by się nie połączyła — usługi i bramka słuchają na `0.0.0.0`. Na hoście opublikowane są tylko bramka (`8080`) i panele diagnostyczne Eureki (`8761`) i RabbitMQ (`15672`), wszystkie na `127.0.0.1`. Porty usług `8101–8104`, Redis `6379` i AMQP `5672` są tylko w `expose` — dostęp do API wyłącznie przez bramkę.
- **Trwałość SQLite:** `DATABASE_URL=sqlite:////data/<nazwa>.db` (cztery ukośniki = ścieżka bezwzględna `/data`), a `/data` to nazwany wolumen usługi (`class_data`, `booking_data`, `membership_data`, `trainer_data`). Wolumen żyje niezależnie od kontenera: `docker compose down` usuwa kontenery, dane zostają; czyści je dopiero `docker compose down -v`. Każda usługa ma swój wolumen (*Database per Service*). W `Dockerfile` katalog `/data` należy do użytkownika `appuser`, więc usługa bez uprawnień roota może utworzyć bazę i pliki dziennika SQLite. Analogicznie `rabbitmq_data` zachowuje trwałe kolejki i wiadomości.
- **Dockerfile usług Pythona:** najpierw `COPY requirements.txt` i `pip install`, potem `COPY app` — zmiana kodu nie unieważnia warstwy z zależnościami (szybka przebudowa). `.dockerignore` wyklucza `.venv`, `tests`, `__pycache__`, `*.db`, więc do obrazu nie trafiają lokalne bazy ani środowisko. `CMD sh -c "exec uvicorn ... --host 0.0.0.0 --port ${SERVICE_PORT}"` — `exec` sprawia, że uvicorn dostaje sygnał zatrzymania od Dockera.
- **Dockerfile Eureki i bramki (multi-stage):** etap `maven:3.9.9-eclipse-temurin-21` pobiera zależności (`dependency:go-offline`, osobna warstwa) i buduje JAR; obraz końcowy `eclipse-temurin:21-jre-alpine` zawiera tylko JRE i JAR — bez Mavena, kodu źródłowego i repozytorium `.m2`.
- **Kolejność startu:** usługi startują dopiero, gdy Eureka, Redis i RabbitMQ są zdrowe (`condition: service_healthy`). Dla RabbitMQ healthcheck sprawdza port AMQP (`check_port_connectivity`), bo samo `ping` odpowiada kilka sekund wcześniej, niż broker przyjmuje połączenia — wtedy Membership i Class nie powiązałyby kolejek przy starcie, a zdarzenia opublikowane przed pierwszą konsumpcją by przepadły (zaobserwowane przy pierwszej wersji z `ping`).

```mermaid
flowchart LR
    U["Klient / testy (host)"] -->|"127.0.0.1:8080"| GW
    U -.->|"panel 127.0.0.1:8761"| EU
    U -.->|"panel 127.0.0.1:15672"| RB
    subgraph NET["sieć Docker Compose (fitness-club_default)"]
        GW["api-gateway :8080"]
        EU["eureka :8761"]
        RD[("redis :6379")]
        RB["rabbitmq :5672"]
        MS["membership-service :8101"]
        TS["trainer-service :8102"]
        CS["class-service :8103"]
        BS["booking-service :8104"]
        GW -->|"lb:// z rejestru"| MS & TS & CS & BS
        GW -.->|"pobiera rejestr"| EU
        MS & TS & CS & BS -.->|"rejestracja INSTANCE_HOST"| EU
        TS -->|"sync: karnet"| MS
        CS -->|"sync: termin trenera"| TS
        BS -->|"sync: zajęcia i karnet"| CS & MS
        TS -->|"session.booked"| RB
        BS -->|"booking.created"| RB
        RB -->|"membership.session-events"| MS
        RB -->|"class.booking-events"| CS
        MS & TS & CS & BS --> RD
    end
    MS --- V1[("membership_data")]
    TS --- V2[("trainer_data")]
    CS --- V3[("class_data")]
    BS --- V4[("booking_data")]
    RB --- V5[("rabbitmq_data")]
```

### Instrukcja zbudowania, uruchomienia i zatrzymania systemu

Wymagany tylko Docker Desktop (JDK, Maven i Python na hoście nie są potrzebne do uruchomienia; Python 3.12+ tylko do testów). Przed startem zatrzymać środowisko z `start.ps1` (porty `8080`, `8761`, `15672` muszą być wolne). `start.ps1` zostaje jako sposób uruchomienia bez kontenerów (LAB1–LAB5).

```powershell
docker compose up --build -d          # budowa obrazów i start całego systemu (pierwszy raz ok. 5-10 min - Maven)
docker compose ps                     # stan: eureka, redis, rabbitmq "(healthy)", reszta "Up"
docker compose logs --tail=30 class-service    # logi jednej usługi (-f = na bieżąco)
# po ok. 40 s (rejestracja w Eurece i odświeżenie rejestru bramki):
curl.exe -i http://127.0.0.1:8080/health
curl.exe -i http://127.0.0.1:8080/api/classes/C-001

# testy jednostkowe (w katalogu każdej usługi, bez kontenerów - fałszywe Redis/Eureka/RabbitMQ):
.\.venv\Scripts\python.exe -m pytest -q
# testy integracyjne (katalog główny, system w kontenerach uruchomiony):
.\.venv\Scripts\python.exe -m pytest tests\integration -q

docker compose restart class-service  # restart pojedynczej usługi
docker compose down                   # zatrzymanie, dane zostają na wolumenach
docker compose down -v                # zatrzymanie i usunięcie wolumenów (czyste bazy przy następnym starcie)
```

### Wyniki weryfikacji i eksperymentów kontenerowych

Pełny system uruchomiony od czystych wolumenów: `docker compose down -v`, `docker compose up --build -d` (19.12.2026). Wszystkie żądania z hosta przez bramkę `127.0.0.1:8080` — każda odpowiedź ma nagłówek `X-Gateway: lab4`.

| Scenariusz weryfikacyjny | Wykonane działanie | Oczekiwany rezultat | Rzeczywisty wynik i obserwacja | Wniosek techniczny |
|---|---|---|---|---|
| Start całego środowiska z `compose.yaml` | `docker compose up --build -d` i sprawdzenie `docker compose ps` oraz panelu Eureki | Wszystkie kontenery działają, usługi mają status `UP` pod nazwami kontenerowymi | `docker compose ps`: 8 kontenerów — `fc-eureka`, `fc-redis`, `fc-rabbitmq` `Up (healthy)`; `fc-membership-service`, `fc-trainer-service`, `fc-class-service`, `fc-booking-service`, `fc-api-gateway` `Up`; na hoście tylko `127.0.0.1:8080`, `127.0.0.1:8761`, `127.0.0.1:15672`. Eureka (`/eureka/apps`, panel): `MEMBERSHIP-SERVICE` (`membership-service:8101`), `TRAINER-SERVICE` (`trainer-service:8102`), `CLASS-SERVICE` (`class-service:8103`), `BOOKING-SERVICE` (`booking-service:8104`) — wszystkie `UP (1)`. Panel RabbitMQ: węzeł `rabbit@rabbitmq`, kolejki `class.booking-events` i `membership.session-events` (durable) zaraz po starcie | `depends_on` z `service_healthy` uruchamia usługi dopiero po gotowości infrastruktury, więc kolejki są wiązane przy starcie; usługi rejestrują się nazwami z sieci Compose (`INSTANCE_HOST`) |
| Izolacja sieciowa usług za bramką | Próba wywołania usługi przez `:8080/api/...` oraz próba bezpośredniego połączenia z nieopublikowanym portem usługi z hosta | Dostęp przez bramkę działa (`200`), port wewnętrzny usługi jest niedostępny z hosta | `curl.exe -i http://127.0.0.1:8080/api/classes/C-001` → `200 OK`, `X-Gateway: lab4`, `X-Cache: MISS`, `bookings_count: 0` (świeża baza z kolumną z LAB5); `curl.exe -i http://127.0.0.1:8103/classes/C-001` → `curl: (7) Failed to connect to 127.0.0.1:8103`; analogicznie `GET /api/memberships/M-001` → `200`, `X-Cache: MISS`, a `http://127.0.0.1:8101/memberships/M-001` → `Failed to connect to 127.0.0.1:8101` | `expose` udostępnia port tylko w sieci Compose; jedynym wejściem do API jest bramka |
| Pełny przepływ synchroniczny i cache (LAB1–LAB4) | Zapis i odczyt przez bramkę (`X-Gateway: lab4`, `X-Cache: MISS/HIT`, wywołanie usługa–usługa z LAB3) | Poprawne odpowiedzi HTTP i działanie cache w kontenerze Redis | nowy karnet `M-003` (`POST /api/memberships`); `GET /api/memberships/M-003` → `200 MISS`, ponownie → `200 HIT` (Redis w kontenerze `redis`); `POST /api/trainers/T-001/availability` → `201 A-003` (29.12 08:00–12:00); `POST /api/classes` → `201 C-003` „Docker LAB6” (Class zarezerwował termin u Trainer przez Eurekę — kontener → kontener, LAB3); `POST /api/bookings` (`C-003`, `M-003`) → `201 B-005` `confirmed`, `X-Event-Id: evt-002350c4ed90` (Booking sprawdził Class i Membership); ponownie → `409 Member already has an active booking for this class`; `class_id: X-1` → `422 string_pattern_mismatch` | wszystkie mechanizmy LAB1–LAB4 (walidacja, reguły 409, cache-aside, Eureka + `lb://`, wywołania usługa–usługa) działają w kontenerach bez zmian w kodzie — zmieniły się tylko adresy w zmiennych środowiskowych |
| Pełny przepływ asynchroniczny (LAB5) | Publikacja zdarzenia przez bramkę i odbieranie i przetwarzanie z kontenera RabbitMQ | Zdarzenie przetworzone idempotentnie, stan zaktualizowany, cache unieważniony | po rezerwacji `B-005`: kolejka `class.booking-events` `Ready: 1`; `GET /api/classes/C-003` → `HIT`, `bookings_count: 0` (spójność ostateczna); `POST /api/classes/consume-events` → `200`, `consumed_messages: 1`, `unique_events_processed: 1`; kolejka `Ready: 0`; `GET` → `MISS`, `bookings_count: 1`, ponownie → `HIT` | zdarzenie przeszło Booking → kontener `rabbitmq` (`amqp://…@rabbitmq:5672`) → Class; ACK po zapisie, `event_id` zapisany w `processed_events` (idempotencja), klucz zajęć usunięty z Redis |
| Trwałość danych na wolumenie po odtworzeniu kontenera | Zapis danych, wykonanie `docker compose down` i ponowne `docker compose up -d`, odczyt danych przez bramkę | Rekord zapisany w SQLite na nazwanym wolumenie przetrwał usunięcie i odtworzenie kontenera | `docker compose down` (kontenery usunięte), `docker volume ls` → `fitness-club_membership_data`, `fitness-club_trainer_data`, `fitness-club_class_data`, `fitness-club_booking_data`, `fitness-club_rabbitmq_data`; `docker compose up -d`; po ok. 60 s: `GET /api/bookings` → 5 rezerwacji (tyle samo co przed `down`), `GET /api/classes/C-003` → `200`, `bookings_count: 1`, `X-Cache: MISS`; `GET /api/memberships/M-003` → `200`, `X-Cache: MISS` | dane SQLite leżą na nazwanych wolumenach i przetrwały usunięcie kontenerów; pierwszy odczyt to `MISS`, bo Redis nie ma wolumenu i po odtworzeniu jego cache jest pusty (cache jest tylko kopią, źródłem prawdy jest baza) |
| Restart pojedynczego kontenera usługi | `docker compose restart <usluga>` i obserwacja logów oraz powrotu komunikacji przez bramkę | Kontener uruchamia się ponownie, odnawia rejestrację i przywraca obsługę tras | `docker compose restart class-service`; `docker compose logs --tail=15 class-service` → `Application startup complete`, `Uvicorn running on http://0.0.0.0:8103`; po ok. 30 s `GET /api/classes/C-003` → `200`, `bookings_count: 1`, `X-Cache: MISS`; `docker compose ps`: `fc-class-service` `Up 3 minutes`, pozostałe kontenery `Up 5–6 minutes` (nie były restartowane) | kontener wraca sam, ponownie rejestruje się w Eurece, a bramka po odświeżeniu rejestru znów kieruje do niego ruch; pozostałe usługi działają bez przerwy, dane zostają na wolumenie |

- **Testy automatyczne:** jednostkowe bez zmian (bez kontenerów, z fałszywymi Redis/Eureka/RabbitMQ): Membership `33 passed`, Trainer `67 passed`, Class `48 passed`, Booking `52 passed`. Integracyjne z hosta na systemie w kontenerach: `pytest tests\integration -q` → **`24 passed`** (LAB4 + LAB5, obie pary usług przez bramkę `:8080`).

![Panel Eureki — 4 usługi UP pod nazwami kontenerów](docs/img/eureka-up.png)

![Panel RabbitMQ — kolejki obu konsumentów, węzeł rabbit@rabbitmq](docs/img/rabbitmq-queues.png)

![docker compose ps i wynik testów integracyjnych](docs/img/docker-ps-pytest.png)

### Wykorzystana dokumentacja techniczna (EK_03) i użycie AI

| Źródło oficjalnej dokumentacji i wersja | Rozwiązywany problem | Zastosowana dyrektywa w `Dockerfile` / `compose.yaml` | Sposób weryfikacji działania |
|---|---|---|---|
| [Docker — Multi-stage builds](https://docs.docker.com/build/building/multi-stage/) (Docker Engine / BuildKit, Docker Desktop) | obraz Eureki i bramki nie powinien zawierać Mavena i kodu źródłowego | `FROM maven:3.9.9-eclipse-temurin-21 AS build` … `FROM eclipse-temurin:21-jre-alpine` + `COPY --from=build .../target/*.jar` | obrazy uruchamiają się (`fc-eureka` `healthy`, bramka odpowiada `200`); w obrazie końcowym tylko JRE i JAR |
| [Docker Compose — Control startup order](https://docs.docker.com/compose/how-tos/startup-order/) i [Compose file — `healthcheck`](https://docs.docker.com/reference/compose-file/services/#healthcheck) (Compose Specification) | usługi startowały, zanim RabbitMQ przyjmował połączenia, i nie wiązały kolejek | `healthcheck` dla `eureka`, `redis`, `rabbitmq` (`check_port_connectivity`), `depends_on: condition: service_healthy` | `docker compose ps` → `(healthy)`; w logach usług brak `RabbitMQ unavailable at startup`; kolejki `class.booking-events` i `membership.session-events` widoczne w panelu od razu po starcie |
| [Docker — Persisting container data (volumes)](https://docs.docker.com/get-started/docker-concepts/running-containers/persisting-container-data/) | dane SQLite ginęły razem z kontenerem | `volumes: class_data:/data` + `DATABASE_URL=sqlite:////data/class.db`, sekcja `volumes:` na poziomie pliku | scenariusz „Trwałość danych”: rekord po `down` / `up -d` nadal dostępny |
| [Docker Compose — Networking](https://docs.docker.com/compose/how-tos/networking/) | jak usługi znajdują Eurekę, Redis i RabbitMQ oraz pod jakim adresem rejestrują się w Eurece | `EUREKA_SERVER_URL=http://eureka:8761`, `REDIS_URL=redis://redis:6379/0`, `INSTANCE_HOST=class-service`, `expose` zamiast `ports` | panel Eureki: `class-service:8103`; bramka trasuje `lb://CLASS-SERVICE` (`200`), port `8103` z hosta niedostępny |

- **AI:** Claude (Anthropic) — fragmenty plików `Dockerfile`, `.dockerignore` i `compose.yaml` oraz opisu w README. Konfiguracja przejrzana, uruchomiona i zweryfikowana przez autorów (`docker compose ps`, panel Eureki, wywołania przez bramkę, testy, scenariusze opisane wyżej); poprawka healthchecku RabbitMQ wynika z obserwacji logów przy pierwszym uruchomieniu.

### Podsumowanie architektury projektu semestralnego (LAB1–LAB6)

- **Mikrousługi na osobę:**
  - Julia — **Class Service** (obiekt domenowy: zajęcia grupowe `GroupClass`, baza `class.db`, właściciel terminów, limitu miejsc i licznika zapisów) i **Booking Service** (rezerwacja `Booking`, baza `booking.db`, właściciel zapisów i listy oczekujących).
  - Dominik — **Membership Service** (karnet `Membership`, baza `app.db`, właściciel ważności i typu karnetu oraz licznika treningów) i **Trainer Service** (trener, blok dostępności, trening personalny, baza `trainer.db`, właściciel kalendarza trenera).
- **Spójność i luźne sprzężenie:** każda usługa odpowiada za jeden obszar domeny (*bounded context*) i jest jedynym właścicielem swoich danych — nikt nie czyta cudzej bazy, dane innej usługi są pobierane przez jej API (sync) albo docierają zdarzeniem (async). Usługi mają własne modele Pydantic zamiast wspólnej biblioteki modeli — powielenie kilku pól jest celowe, bo wspólny model wiązałby wdrożenia usług (świadome odejście od DRY między usługami). Ograniczamy łańcuchy wywołań synchronicznych do tych, od których zależy decyzja (np. czy karnet jest aktywny), a skutki uboczne idą zdarzeniami — to chroni przed *rozproszonym monolitem*, w którym awaria jednej usługi blokuje wszystkie.
- **Komunikacja synchroniczna:** klient → API Gateway (`lb://` z rejestru Eureki, `StripPrefix`, `X-Gateway`) → usługa; usługa → usługa przez Eurekę (`do_service`) dla walidacji: Trainer → Membership, Class → Trainer (z kompensacją `DELETE` — krok orkiestrowany), Booking → Class i Membership. **Asynchroniczna:** RabbitMQ, wymiennik `topic` `pawoom.events`, zdarzenia `PersonalSessionBooked` (Trainer → Membership) i `BookingCreated` (Booking → Class), konsumenci idempotentni po `event_id` — Saga w wariancie **choreografii** (producent nie zna konsumentów).
- **Ewolucja kontraktu, Strangler Fig, CI/CD i Kubernetes:**
  - **Wersjonowanie API:** zmiany wstecznie zgodne (nowe pola opcjonalne, *tolerant reader* po stronie konsumentów — konsumenci zdarzeń już ignorują nieznane pola); zmiana łamiąca → nowa wersja ścieżki (`/api/v2/...`) jako osobna trasa w bramce, stara działa do wygaszenia. W zdarzeniach — nowe pola dodawane, nazwy nie zmieniane; ewentualnie nowy `event_type` / klucz routingu.
  - **Strangler Fig:** bramka jest jedynym wejściem, więc fragment funkcji można przenieść do nowej usługi, zmieniając tylko trasę w `application.yml` (np. `/api/classes/*/waitlist` już dziś trafia do Booking, a nie do Class) — klient nie widzi zmiany.
  - **CI/CD:** przy każdym PR — testy jednostkowe każdej usługi (bez infrastruktury, fałszywe Redis/Eureka/RabbitMQ), budowa obrazów (`docker compose build`), start systemu i `pytest tests/integration`; po merge — obrazy tagowane wersją/commitem i wypychane do rejestru (np. GHCR).
  - **Kubernetes:** każda usługa jako `Deployment` + `Service` (nazwa DNS jak w Compose), bramka jako `Ingress`/`LoadBalancer`, bazy na `PersistentVolumeClaim` (dla wielu replik SQLite trzeba by zamienić na serwer bazy), konfiguracja w `ConfigMap`/`Secret` zamiast `environment`, `readinessProbe`/`livenessProbe` na `/health` w miejsce healthchecków Compose; odkrywanie usług może przejąć DNS Kubernetesa zamiast Eureki.
