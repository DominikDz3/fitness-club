# Fitness Club — System mikrousługowy

Projekt przedmiotu „Projektowanie aplikacji webowych opartych o mikrousługi” (LAB1–LAB6). System obsługi klubu fitness: karnety, trenerzy i treningi personalne, zajęcia grupowe oraz zapisy na zajęcia. Cztery mikrousługi FastAPI (każda z własną bazą SQLite i cache Redis) rejestrują się w Eurece, klient korzysta z nich wyłącznie przez Spring Cloud Gateway, skutki operacji są rozsyłane zdarzeniami przez RabbitMQ, a całość uruchamia jedno polecenie `docker compose up --build -d`.

> Szczegółowy przebieg i wyniki każdego etapu (LAB3–LAB6, wszystkie tabele eksperymentów) są w [docs/etapy-LAB1-LAB6.md](docs/etapy-LAB1-LAB6.md), a projekt domeny, model i kontrakt API każdej usługi (LAB1–LAB2) — w README usług: [Membership](membership-service/README.md), [Trainer](trainer-service/README.md), [Class](class-service/README.md), [Booking](booking-service/README.md).

**Spis treści:** [1. Autorzy](#1-autorzy-i-podział-odpowiedzialności) · [2. Domena i DDD](#2-opis-domeny-biznesowej-i-granice-kontekstów-ddd) · [3. Architektura i kontenery](#3-architektura-systemu-i-konfiguracja-kontenerowa-lab1lab6) · [4. Komunikacja synchroniczna](#4-kontrakty-komunikacji-synchronicznej-api-gateway--rest--eureka) · [5. Komunikacja asynchroniczna](#5-kontrakty-komunikacji-asynchronicznej-rabbitmq--saga) · [6. Uruchomienie](#6-instrukcja-uruchomienia-testowania-i-zatrzymania-systemu) · [7. Wyniki i awarie](#7-wyniki-weryfikacji-i-eksperymentów-awarii-lab1lab6) · [8. Dokumentacja i AI](#8-wykorzystana-dokumentacja-techniczna-ek_03-oraz-deklaracja-ai)

---

## 1. Autorzy i podział odpowiedzialności

### Autor: Julia Chmura, nr albumu: 131414

- **Mikrousługi:**
  - **Class Service** (`class-service/`, `:8103`, `CLASS-SERVICE`) — zajęcia grupowe: termin, prowadzący trener, limit miejsc, status, licznik zapisów (`bookings_count`). Własne dane: tabele `group_classes`, `processed_events` w `class.db`. Endpointy: `GET /classes`, `GET /classes/{id}`, `POST /classes`, `PATCH /classes/{id}/cancel`, `PATCH /classes/{id}/finish`, `POST /classes/consume-events`.
  - **Booking Service** (`booking-service/`, `:8104`, `BOOKING-SERVICE`) — zapisy członków na zajęcia, lista rezerwowa i awans z niej, obecność. Własne dane: tabela `bookings` w `booking.db`. Endpointy: `GET /bookings`, `GET /bookings/{id}`, `POST /bookings`, `PATCH /bookings/{id}/cancel`, `PATCH /bookings/{id}/attend`, `GET /classes/{id}/waitlist`.
- **Wkład w infrastrukturę i testy:** cache Redis w Membership (LAB2); rejestracja Class i Booking w Eurece, przepływy Class → Trainer (rezerwacja terminu z kompensacją) oraz Booking → Class i Booking → Membership (LAB3); trasy bramki dla Class i Booking, w tym `class-waitlist`, testy integracyjne `test_gateway_class_booking.py` (LAB4); zdarzenie `BookingCreated` (Booking publikuje, Class konsumuje idempotentnie), testy `test_booking_events.py`, `test_rabbitmq_class_booking.py` (LAB5); baza konteneryzacji — `eureka-server/` w repo, `gateway/Dockerfile`, szkielet `compose.yaml` z healthcheckami i wolumenami, kontenery Class i Booking, scenariusze LAB6 i ich dokumentacja (LAB6); scenariusze awarii i README etapów.

### Autor: Dominik Dziadosz, nr albumu: 131428

- **Mikrousługi:**
  - **Membership Service** (`membership-service/`, `:8101`, `MEMBERSHIP-SERVICE`) — karnety członków: typ, okres ważności, status, zawieszanie i wznawianie, licznik umówionych treningów personalnych (`sessions_booked`). Własne dane: tabele `memberships`, `processed_events` w `app.db`. Endpointy: `GET /memberships`, `GET /memberships/{id}`, `POST /memberships`, `PATCH /memberships/{id}/suspend`, `PATCH /memberships/{id}/resume`, `POST /memberships/consume-events`.
  - **Trainer Service** (`trainer-service/`, `:8102`, `TRAINER-SERVICE`) — trenerzy i ich status, bloki dostępności, treningi personalne i kalendarz trenera (jedyny właściciel kalendarza, sprawdza kolizje). Własne dane: tabele `trainers`, `availability_blocks`, `training_sessions` w `trainer.db`. Endpointy: `GET /trainers`, `GET /trainers/{id}`, `PATCH /trainers/{id}/status`, `GET/POST /trainers/{id}/availability`, `GET /trainers/{id}/schedule`, `GET /sessions`, `GET /sessions/{id}`, `POST /sessions`, `PATCH /sessions/{id}/cancel`; wewnętrznie (bez trasy w bramce) `POST/DELETE /trainers/{id}/reservations`.
- **Wkład w infrastrukturę i testy:** cache Redis w Booking (LAB2); rejestracja Membership i Trainer w Eurece, przepływ Trainer → Membership (LAB3); bramka `gateway/` z trasami, testy integracyjne `test_gateway_membership_trainer.py`, bramka w `start.ps1` (LAB4); zdarzenie `PersonalSessionBooked` (Trainer publikuje, Membership konsumuje), testy `test_session_events.py`, `test_rabbitmq_membership_trainer.py`, RabbitMQ w `start.ps1` (LAB5); kontenery Membership i Trainer (LAB6); panel demonstracyjny `UI/` (nginx, `:8081`).

Infrastruktura (`eureka`, `api-gateway`, `redis`, `rabbitmq`, `ui`) jest wspólna i nie jest liczona do usług domenowych. Każda osoba ma dwie własne mikrousługi domenowe.

---

## 2. Opis domeny biznesowej i granice kontekstów (DDD)

**Problem biznesowy.** Klub fitness sprzedaje karnety różnych typów, zatrudnia trenerów prowadzących treningi personalne i zajęcia grupowe z ograniczoną liczbą miejsc. Recepcja i członkowie potrzebują jednego systemu, który: pilnuje ważności i typu karnetu przy każdej rezerwacji, nie dopuszcza do kolizji w kalendarzu trenera, prowadzi zapisy z listą rezerwową (automatyczny awans po rezygnacji) i pokazuje liczniki (umówione treningi na karnecie, liczba zapisów na zajęciach). System jest podzielony na cztery konteksty, bo te obszary zmieniają się w różnym tempie (grafik raz w tygodniu, zapisy wiele razy dziennie) i mają różnych właścicieli danych.

### Słownik pojęć domenowych (Ubiquitous Language)

| Pojęcie | Znaczenie w systemie | Kontekst |
|---|---|---|
| **Członek** (`member_id`, np. `U-100`) | osoba korzystająca z klubu; system zna tylko jej identyfikator | Membership |
| **Karnet** (`Membership`, `M-001`) | uprawnienie członka na okres `valid_from`–`valid_to`; jeden bieżący karnet na członka | Membership |
| **Typ karnetu** | `open` — wszystkie zajęcia; `morning` — tylko zajęcia rozpoczynające się przed 12:00; `gym_only` — bez zajęć grupowych | Membership |
| **Status karnetu** | `active`, `suspended` (pauza), `expired` (po `valid_to`) | Membership |
| **Zawieszenie (pauza)** | wstrzymanie karnetu na 1–30 dni; przedłuża ważność o tyle samo dni | Membership |
| **Trener** (`T-001`) | osoba prowadząca treningi i zajęcia; status `active` / `inactive` | Trainer |
| **Blok dostępności** (`A-001`) | przedział czasu, w którym trener może prowadzić zajęcia lub treningi | Trainer |
| **Trening personalny** (`Session`, `S-001`) | spotkanie trenera z jednym członkiem; status `scheduled` / `cancelled` | Trainer |
| **Kalendarz trenera** (`schedule`) | treningi personalne + zarezerwowane terminy zajęć; jedno miejsce sprawdzania kolizji | Trainer |
| **Rezerwacja terminu trenera** | wpis zajęć grupowych w kalendarzu trenera, tworzony i zwalniany przez Class Service | Trainer |
| **Zajęcia grupowe** (`GroupClass`, `C-001`) | jednorazowe zajęcia z nazwą, terminem, trenerem i limitem miejsc; status `scheduled` / `finished` / `cancelled` | Class |
| **Limit miejsc** (`capacity`) | maksymalna liczba potwierdzonych uczestników (1–50) | Class |
| **Licznik zapisów** (`bookings_count`) | liczba przyjętych zapisów na zajęcia, aktualizowana zdarzeniem `BookingCreated` | Class |
| **Zapis** (`Booking`, `B-001`) | zgłoszenie członka (karnetu) na zajęcia; status `confirmed`, `waitlisted`, `cancelled`, `attended` | Booking |
| **Lista rezerwowa** | zapisy `waitlisted` w kolejności zgłoszeń; po rezygnacji pierwsza osoba dostaje `confirmed` | Booking |
| **Zdarzenie domenowe** | fakt w czasie przeszłym (`PersonalSessionBooked`, `BookingCreated`) publikowany po zatwierdzeniu zmiany | wszystkie |

### Mikrousługi, właściciele danych i reguły

| Kontekst / usługa | Właściciel | Baza (wolumen) | Agregaty i tabele | Najważniejsze reguły biznesowe | Dane z innych kontekstów (tylko identyfikatory) |
|---|--------|---|---|---|---|
| **Membership** `:8101` | Dominik | `app.db` (`membership_data`) | `memberships`, `processed_events` | jeden bieżący karnet na członka (409); `valid_to` po `valid_from` (422); pauza 1–30 dni (422), tylko dla `active` (409); statusy wyliczane z dat | — |
| **Trainer** `:8102` | Dominik | `trainer.db` (`trainer_data`) | `trainers`, `availability_blocks`, `training_sessions` | trening 30–120 min (422); tylko w bloku dostępności i bez kolizji (409); trener `inactive` nie prowadzi (409); karnet musi być `active` i ważny w dniu treningu (409) | `membership_id`, `class_id` (rezerwacje) |
| **Class** `:8103` | Julia  | `class.db` (`class_data`) | `group_classes`, `processed_events` | limit 1–50, koniec po początku (422); termin musi zostać zarezerwowany u trenera (404/409); zmiany statusu tylko ze `scheduled` (409) | `trainer_id` |
| **Booking** `:8104` | Julia  | `booking.db` (`booking_data`) | `bookings` | zajęcia `scheduled` (409); karnet `active`, ważny w dniu zajęć, typ pasujący do godziny (409); jeden aktywny zapis członka na zajęcia (409); wolne miejsce → `confirmed`, brak → `waitlisted`; awans z listy po rezygnacji | `class_id`, `membership_id` |

Żadna usługa nie czyta bazy innej usługi ani nie współdzieli modeli — dane z innych kontekstów pobiera przez API (synchronicznie, gdy od nich zależy decyzja) albo dostaje w zdarzeniu (asynchronicznie, gdy to skutek już podjętej decyzji).

### Diagram granic kontekstów (DDD)

```mermaid
flowchart LR
    subgraph MEM["Kontekst: Karnety (Membership Service)"]
        M1["Karnet, typ, status, pauza<br/>licznik treningów PT"]
        MDB[("app.db")]
    end
    subgraph TRN["Kontekst: Trenerzy (Trainer Service)"]
        T1["Trener, blok dostępności<br/>trening personalny, kalendarz"]
        TDB[("trainer.db")]
    end
    subgraph CLS["Kontekst: Zajęcia (Class Service)"]
        C1["Zajęcia grupowe, limit miejsc<br/>licznik zapisów"]
        CDB[("class.db")]
    end
    subgraph BKG["Kontekst: Zapisy (Booking Service)"]
        B1["Zapis, lista rezerwowa<br/>obecność"]
        BDB[("booking.db")]
    end
    M1 --- MDB
    T1 --- TDB
    C1 --- CDB
    B1 --- BDB
    TRN -->|"sync: czy karnet aktywny? (GET /memberships/id)"| MEM
    CLS -->|"sync: rezerwacja terminu (POST/DELETE reservations)"| TRN
    BKG -->|"sync: zajęcia - status, limit (GET /classes/id)"| CLS
    BKG -->|"sync: karnet - status, typ (GET /memberships/id)"| MEM
    TRN -. "async: PersonalSessionBooked" .-> MEM
    BKG -. "async: BookingCreated" .-> CLS
```

Linie ciągłe — zapytania synchroniczne (klient-dostawca, kontekst wywołujący przyjmuje model dostawcy przez API i czyta tylko potrzebne pola, czyli *tolerant reader*); przerywane — zdarzenia domenowe przez RabbitMQ.

---

## 3. Architektura systemu i konfiguracja kontenerowa (LAB1–LAB6)

```mermaid
flowchart TB
    U["Przeglądarka / curl / testy (host)"]
    U -->|"127.0.0.1:8081"| UI
    U -->|"127.0.0.1:8080"| GW
    U -.->|"panele 127.0.0.1:8761, :15672"| EU & RB
    subgraph NET["sieć Docker Compose (fitness-club_default)"]
        UI["ui (nginx) :80"]
        GW["api-gateway :8080<br/>Spring Cloud Gateway"]
        EU["eureka :8761"]
        RD[("redis :6379")]
        RB["rabbitmq :5672<br/>exchange pawoom.events"]
        MS["membership-service :8101"]
        TS["trainer-service :8102"]
        CS["class-service :8103"]
        BS["booking-service :8104"]
        UI -->|"/api/* (proxy)"| GW
        GW -->|"lb:// z rejestru"| MS & TS & CS & BS
        GW -.->|"pobiera rejestr"| EU
        MS & TS & CS & BS -.->|"rejestracja INSTANCE_HOST"| EU
        TS -->|"sync"| MS
        CS -->|"sync"| TS
        BS -->|"sync"| CS & MS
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

### Kontenery w `compose.yaml`

| Usługa w `compose.yaml` | Obraz / `Dockerfile` | Port wewnętrzny (`expose`) | Port na hoście (`ports`) | Zmienne środowiskowe, wolumeny, `depends_on` |
|---|---|---|---|---|
| `eureka` | `./eureka-server/Dockerfile` (multi-stage: `maven:3.9.9-eclipse-temurin-21` → `eclipse-temurin:21-jre-alpine`) | `8761` | `127.0.0.1:8761:8761` (panel) | healthcheck `wget /eureka/apps` |
| `redis` | `redis:7-alpine` | `6379` | brak | healthcheck `redis-cli ping` |
| `rabbitmq` | `rabbitmq:3.13-management-alpine` | `5672` | `127.0.0.1:15672:15672` (panel) | `RABBITMQ_DEFAULT_USER/PASS=guest`, `hostname: rabbitmq`, wolumen `rabbitmq_data:/var/lib/rabbitmq`, healthcheck `rabbitmq-diagnostics check_port_connectivity` |
| `membership-service` | `./membership-service/Dockerfile` (`python:3.12-slim`) | `8101` | brak | `SERVICE_NAME=MEMBERSHIP-SERVICE`, `INSTANCE_HOST=membership-service`, `DATABASE_URL=sqlite:////data/app.db`, `REDIS_URL=redis://redis:6379/0`, `EUREKA_SERVER_URL=http://eureka:8761`, `RABBITMQ_URL=amqp://guest:guest@rabbitmq:5672/%2F`, `CACHE_PREFIX`; wolumen `membership_data:/data`; `depends_on` eureka, redis, rabbitmq `service_healthy` |
| `trainer-service` | `./trainer-service/Dockerfile` | `8102` | brak | jak wyżej: `TRAINER-SERVICE`, `sqlite:////data/trainer.db`, wolumen `trainer_data:/data` |
| `class-service` | `./class-service/Dockerfile` | `8103` | brak | jak wyżej: `CLASS-SERVICE`, `sqlite:////data/class.db`, wolumen `class_data:/data` |
| `booking-service` | `./booking-service/Dockerfile` | `8104` | brak | jak wyżej: `BOOKING-SERVICE`, `sqlite:////data/booking.db`, wolumen `booking_data:/data` |
| `api-gateway` | `./gateway/Dockerfile` (multi-stage jak Eureka) | `8080` | `127.0.0.1:8080:8080` | `SERVER_ADDRESS=0.0.0.0`, `GATEWAY_EUREKA_URL=http://eureka:8761/eureka/`; `depends_on` eureka `service_healthy` + 4 usługi |
| `ui` | `./UI/Dockerfile` (`nginx:1.27-alpine`, statyczna strona) | `80` | `127.0.0.1:8081:80` | `depends_on` api-gateway; nginx przekazuje `/api/*` do `api-gateway:8080` (ta sama domena, bez CORS) |

Wspólne ustawienia czterech usług Pythona są w bloku `x-python-service` dołączanym kotwicą YAML (`<<: *python-service`).

### Izolacja sieciowa, spójność i luźne sprzężenie

- **Izolacja:** usługi, Redis i AMQP mają tylko `expose` — są osiągalne wyłącznie w sieci Compose. Z hosta dostępne są: bramka `127.0.0.1:8080` (jedyne wejście do API), panel UI `:8081` (który i tak woła bramkę) oraz panele diagnostyczne Eureki `:8761` i RabbitMQ `:15672`. Wszystkie porty opublikowane są na `127.0.0.1`, więc nie są widoczne z sieci lokalnej.
- **`0.0.0.0` i nazwy DNS:** w kontenerze `127.0.0.1` to sam kontener, więc procesy słuchają na `0.0.0.0`, a adresy innych komponentów to nazwy usług Compose (`eureka`, `redis`, `rabbitmq`). Usługi rejestrują się w Eurece z `INSTANCE_HOST=<nazwa usługi>`, dlatego bramka i inne usługi łączą się pod adres `class-service:8103`, który Docker zamienia na IP kontenera.
- **Trwałość:** każda usługa ma własny nazwany wolumen z bazą SQLite (*Database per Service*); `docker compose down` usuwa kontenery, ale nie wolumeny.
- **Wysoka spójność:** każda usługa odpowiada za jeden kontekst i jest jedynym właścicielem swoich tabel; zmiany reguł karnetu dotyczą tylko Membership, kalendarza — tylko Trainer.
- **Luźne sprzężenie:** usługi znają się tylko po nazwie logicznej (Eureka) i kontrakcie HTTP/zdarzenia, nie po adresie ani bazie. Modele Pydantic są osobne w każdej usłudze (świadome odejście od DRY między usługami — wspólna biblioteka modeli wiązałaby wdrożenia). Wywołania synchroniczne są tylko tam, gdzie od odpowiedzi zależy decyzja; skutki uboczne (liczniki) idą zdarzeniami, więc awaria konsumenta nie blokuje producenta — to chroni przed *rozproszonym monolitem*.

---

## 4. Kontrakty komunikacji synchronicznej (API Gateway + REST + Eureka)

### Trasy bramki (`gateway/src/main/resources/application.yml`)

| Ścieżka klienta (`127.0.0.1:8080`) | Trasa (`id`) | `uri` | Ścieżka w usłudze po `StripPrefix=1` |
|---|---|---|---|
| `/api/memberships`, `/api/memberships/{id}`, `.../{id}/suspend`, `.../{id}/resume`, `/api/memberships/consume-events` | `memberships` | `lb://MEMBERSHIP-SERVICE` | `/memberships/...` |
| `/api/trainers`, `/api/trainers/{id}`, `.../{id}/status`, `.../{id}/availability`, `.../{id}/schedule` | `trainers` | `lb://TRAINER-SERVICE` | `/trainers/...` (bez `/reservations` — tylko wewnętrznie dla Class) |
| `/api/sessions`, `/api/sessions/{id}`, `.../{id}/cancel` | `sessions` | `lb://TRAINER-SERVICE` | `/sessions/...` |
| `/api/classes`, `/api/classes/{id}`, `.../{id}/cancel`, `.../{id}/finish`, `/api/classes/consume-events` | `classes` | `lb://CLASS-SERVICE` | `/classes/...` |
| `/api/classes/{id}/waitlist` | `class-waitlist` | `lb://BOOKING-SERVICE` | `/classes/{id}/waitlist` (lista rezerwowa należy do zapisów) |
| `/api/bookings`, `/api/bookings/{id}`, `.../{id}/cancel`, `.../{id}/attend` | `bookings` | `lb://BOOKING-SERVICE` | `/bookings/...` |

Bramka nie ma logiki biznesowej: dopasowuje `Path`, usuwa `/api`, wybiera instancję z rejestru Eureki (`lb://`) i dodaje nagłówek `X-Gateway: lab4`. Limity: `connect-timeout: 1000` ms, `response-timeout: 5s`. Ścieżka bez trasy → 404 bramki (format WebFlux, bez `X-Gateway`); brak rekordu → 404 usługi (`{"detail": ...}` z `X-Gateway`).

### Wywołania usługa–usługa (Eureka, `do_service`, timeout 3 s)

| Wywołujący → wywoływany | Kiedy | Żądanie | Mapowanie błędów zależności |
|---|---|---|---|
| Trainer → Membership | `POST /sessions` | `GET /memberships/{id}` | 404 → 404 `Membership not found`; karnet nieaktywny / poza ważnością → 409; inny błąd HTTP lub zła odpowiedź → 502; brak instancji, połączenia, timeout → 503 |
| Class → Trainer | `POST /classes`, `PATCH /classes/{id}/cancel` | `POST /trainers/{id}/reservations`, `DELETE /trainers/{id}/reservations/{class_id}` | 404 → 404; kolizja, trener nieaktywny, poza dostępnością → 409 z komunikatem Trainera; 422/inny błąd → 502; brak połączenia → kompensacja `DELETE` i 503 |
| Booking → Class, Booking → Membership | `POST /bookings` | `GET /classes/{id}`, potem `GET /memberships/{id}` | 404 → 404; zajęcia nie `scheduled`, karnet nieaktywny, zły typ, poza ważnością → 409; inny błąd → 502; brak połączenia → 503 |

### Specyfikacja wybranych endpointów (przez bramkę)

**Utworzenie karnetu** — `POST /api/memberships`
```json
{"member_id": "U-300", "type": "open", "valid_from": "2026-12-19", "valid_to": "2027-12-19"}
```
→ `201` `{"id":"M-003","member_id":"U-300","type":"open","valid_from":"2026-12-19","valid_to":"2027-12-19","status":"active","suspended_until":null,"sessions_booked":0}`
· `422` — `valid_to` przed `valid_from` (`Value error, valid_to must be after valid_from`) · `409` `{"detail":"Member already has a current membership"}`

**Odczyt karnetu** — `GET /api/memberships/M-001` → `200` + `X-Cache: MISS` / `HIT` · `404` `{"detail":"Membership not found"}`

**Utworzenie zajęć** (Class → Trainer) — `POST /api/classes`
```json
{"name": "Docker LAB6", "trainer_id": "T-001", "capacity": 5, "starts_at": "2026-12-29T10:00:00", "ends_at": "2026-12-29T11:00:00"}
```
→ `201` `{"id":"C-003","name":"Docker LAB6","trainer_id":"T-001","starts_at":"2026-12-29T10:00:00","ends_at":"2026-12-29T11:00:00","capacity":5,"status":"scheduled","bookings_count":0}`
· `404` `Trainer not found` · `409` `Class is outside trainer availability` / `Trainer is inactive` / `Trainer already has a session at this time` · `502` `Trainer Service returned an HTTP error` · `503` `Trainer Service is unavailable`

**Zapis na zajęcia** (Booking → Class + Membership, publikacja zdarzenia) — `POST /api/bookings`
```json
{"class_id": "C-003", "membership_id": "M-003"}
```
→ `201` `{"id":"B-005","class_id":"C-003","membership_id":"M-003","status":"confirmed","created_at":"2026-12-19T12:17:47"}` + nagłówek `X-Event-Id: evt-002350c4ed90`
· `422` `String should match pattern '^C-\d{3,}$'` (np. `"class_id": "X-1"`) · `404` `Class not found` / `Membership not found` · `409` `Member already has an active booking for this class` / `Membership is not active (status 'expired')` / `Membership type 'gym_only' does not include group classes` / `Class is not open for booking (status 'cancelled')` · `502` `Class Service returned an HTTP error` · `503` `Class Service is unavailable` / `Membership Service is unavailable` / `RabbitMQ broker is unavailable`

**Trening personalny** (Trainer → Membership, publikacja zdarzenia) — `POST /api/sessions`
```json
{"trainer_id": "T-001", "membership_id": "M-006", "starts_at": "2026-12-09T09:00:00", "ends_at": "2026-12-09T10:00:00"}
```
→ `201` + `X-Event-Id` · `422` `session must last from 30 to 120 minutes` · `409` `Session is outside trainer availability` / `Membership is not active (status 'expired')` · `503` `Membership Service is unavailable`

Pełne kontrakty każdej usługi (wszystkie endpointy, modele, przykłady) — w README usług, sekcja „Kontrakt API”.

### Cache-aside w Redis (LAB2)

- **Klucz:** `{CACHE_PREFIX}:{zasób}:{id}`, np. `lab6:fitness-club:class-service:class:C-001`; każda usługa ma własny prefiks, więc nie widzi kluczy innych usług.
- **Odczyt `GET /{zasób}/{id}`:** najpierw Redis (`X-Cache: HIT`); przy braku — baza SQLite, zapis do Redis z **TTL 60 s** (`CACHE_TTL_SECONDS`) i `X-Cache: MISS`. Odpowiedzi 404 nie są cache'owane.
- **Unieważnienie:** po udanej zmianie (`suspend`, `resume`, `cancel`, `finish`, `attend`) najpierw commit w bazie, potem `DEL` klucza; konsumenci zdarzeń (LAB5) też usuwają klucz po zapisie.
- **Awaria Redis:** klient ma timeout 0,3 s bez ponowień; błąd odczytu → dane z bazy z `X-Cache: BYPASS`, błąd `DEL` → zmiana w bazie zostaje, ostrzeżenie w logu (stara wartość może przetrwać do końca TTL).

### Diagram sekwencji — zapis na zajęcia (synchronicznie)

```mermaid
sequenceDiagram
    autonumber
    participant K as Klient / UI
    participant G as API Gateway :8080
    participant E as Eureka
    participant B as Booking Service
    participant C as Class Service
    participant R as Redis
    participant M as Membership Service
    participant DB as booking.db
    G->>E: pobranie rejestru (okresowo)
    B->>E: pobranie rejestru (okresowo)
    K->>G: POST /api/bookings {"class_id":"C-003","membership_id":"M-003"}
    G->>B: POST /bookings (lb://BOOKING-SERVICE, StripPrefix=1)
    B->>B: walidacja Pydantic (422)
    B->>C: GET /classes/C-003 (adres z kopii rejestru)
    C->>R: GET klucz zajęć
    alt HIT
        R-->>C: JSON zajęć
    else MISS
        C->>C: odczyt z class.db
        C->>R: SET klucz, TTL 60 s
    end
    C-->>B: 200 (status, termin, capacity)
    B->>M: GET /memberships/M-003
    M-->>B: 200 (status, typ, ważność)
    alt reguły spełnione
        B->>DB: commit zapisu (confirmed / waitlisted)
        B-->>G: 201 + X-Event-Id
        G-->>K: 201 + X-Gateway: lab4
    else zajęcia / karnet odrzucone, duplikat
        B-->>G: 404 / 409
        G-->>K: 404 / 409 + X-Gateway: lab4
    else Class lub Membership niedostępne
        B-->>G: 503
        G-->>K: 503 + X-Gateway: lab4
    end
```

---

## 5. Kontrakty komunikacji asynchronicznej (RabbitMQ + Saga)

### Przepływ zdarzeń

| Element | Zdarzenie 1 (Dominik)                                    | Zdarzenie 2 (Julia)                                    |
|---|----------------------------------------------------------|--------------------------------------------------------|
| Producent i operacja | Trainer Service, `POST /sessions` po commicie            | Booking Service, `POST /bookings` po commicie          |
| `event_type` | `PersonalSessionBooked`                                  | `BookingCreated`                                       |
| Exchange | `pawoom.events`, `topic`, `durable=True`                 | `pawoom.events`, `topic`, `durable=True`               |
| `routing_key` | `session.booked`                                         | `booking.created`                                      |
| Kolejka (deklaruje konsument) | `membership.session-events`, `durable=True`              | `class.booking-events`, `durable=True`                 |
| Konsument | Membership, `POST /memberships/consume-events`           | Class, `POST /classes/consume-events`                  |
| Skutek | `sessions_booked += 1` na karnecie, `DEL` klucza karnetu | `bookings_count += 1` na zajęciach, `DEL` klucza zajęć |

Wiadomości są trwałe (`delivery_mode` persistent), a dane brokera leżą na wolumenie `rabbitmq_data`. Konsumpcja jest wyzwalana endpointem (`basic_get` w pętli, do opróżnienia kolejki) — w panelu UI przycisk „Przetwórz zdarzenia z kolejki”.

### Przykładowe zdarzenia (JSON)

```json
{"event_id": "evt-38d14da32780", "event_type": "BookingCreated", "booking_id": "B-013",
 "class_id": "C-016", "membership_id": "M-016", "status": "confirmed",
 "occurred_at": "2026-12-10T20:33:44+00:00"}
```
```json
{"event_id": "evt-3f9a1c2b7d10", "event_type": "PersonalSessionBooked", "session_id": "S-005",
 "trainer_id": "T-001", "membership_id": "M-006", "starts_at": "2026-12-09T09:00:00",
 "ends_at": "2026-12-09T10:00:00", "occurred_at": "2026-12-08T21:10:44.208000+00:00"}
```

### Gwarancje: ACK/NACK, idempotencja, cache

- **Publikacja po commicie:** odrzucona operacja (404/409/422) nie publikuje niczego. Gdy broker jest niedostępny, świeżo zapisany rekord jest usuwany (**kompensacja**) i klient dostaje `503 RabbitMQ broker is unavailable` — może bezpiecznie ponowić. Ograniczenie: awaria procesu dokładnie między commitem a publikacją zgubiłaby zdarzenie; pełne rozwiązanie to *Transactional Outbox*.
- **Odbiór:** `basic_get(auto_ack=False)`; `basic_ack` dopiero po commicie zmiany w bazie. Błąd zapisu → `basic_nack(requeue=True)` (wiadomość wraca, endpoint 500). Wiadomość bez `event_id` / identyfikatora zasobu albo dla nieistniejącego zasobu → ACK i pominięcie z wpisem w logu; nie-JSON → `basic_nack(requeue=False)`.
- **Idempotencja:** w jednej transakcji SQLite konsument sprawdza `event_id` w tabeli `processed_events`, zwiększa licznik i zapisuje `event_id` (klucz główny). Duplikat (dostarczenie *at-least-once*) jest potwierdzany bez zmiany stanu.
- **Cache:** `DEL` klucza zasobu w Redis dopiero po commicie i tylko gdy zdarzenie zostało zastosowane — następny odczyt to `MISS` z nowym stanem.
- **Tolerant reader:** konsument czyta tylko potrzebne pola; nowe pola u producenta nie psują konsumenta.
- **Saga — choreografia:** producent nie zna konsumentów, każdy kontekst reaguje sam na zdarzenie. (Rezerwacja terminu trenera przez Class z kompensacją `DELETE` to z kolei krok orkiestrowany synchronicznie przez Class Service.)
- **Spójność ostateczna:** między `POST` a konsumpcją licznik w drugim kontekście pokazuje stary stan.

### Diagram sekwencji — zdarzenie `BookingCreated`

```mermaid
sequenceDiagram
    autonumber
    participant K as Klient / UI
    participant G as API Gateway
    participant B as Booking Service
    participant X as RabbitMQ (pawoom.events)
    participant Q as Kolejka class.booking-events
    participant C as Class Service
    participant DB as class.db
    participant R as Redis
    C->>X: przy starcie: exchange_declare, queue_declare, queue_bind(booking.created)
    K->>G: POST /api/bookings
    G->>B: POST /bookings
    B->>B: walidacja, Class + Membership (sync), commit
    alt broker dostępny
        B->>X: publish booking.created (persistent)
        X->>Q: routing po kluczu
        B-->>K: 201 + X-Event-Id
    else broker niedostępny
        B->>B: kompensacja: usunięcie zapisu
        B-->>K: 503 RabbitMQ broker is unavailable
    end
    Note over Q: wiadomość czeka (Ready: 1), także gdy Class nie działa
    K->>G: POST /api/classes/consume-events
    G->>C: POST /classes/consume-events
    C->>Q: basic_get(auto_ack=False)
    Q-->>C: BookingCreated
    alt nowe event_id
        C->>DB: transakcja: bookings_count += 1, INSERT processed_events
        C->>R: DEL klucza zajęć
        C->>Q: basic_ack
    else event_id już przetworzone (duplikat)
        C->>Q: basic_ack (bez zmiany stanu)
    else błąd zapisu
        C->>Q: basic_nack(requeue=True)
    end
    C-->>K: 200 {"consumed_messages": n, "unique_events_processed": m}
```

---

## 6. Instrukcja uruchomienia, testowania i zatrzymania systemu

**Wymagania:** Docker Desktop (z Docker Compose v2). Do testów z hosta: Python 3.12+. JDK, Maven i Python nie są potrzebne do samego uruchomienia — obrazy budują się w Dockerze. Wolne porty `8080`, `8081`, `8761`, `15672` (jeśli działało środowisko z `start.ps1` z LAB1–LAB5, trzeba je najpierw zatrzymać: okna usług i bramki, `docker stop lab2-redis lab5-rabbitmq`).

**Uruchomienie** (katalog główny repozytorium):
```powershell
docker compose up --build -d      # pierwszy raz ok. 5-10 min (Maven pobiera zależności Eureki i bramki)
docker compose ps                 # eureka, redis, rabbitmq "(healthy)", reszta "Up"
docker compose logs --tail=30 class-service    # logi wybranej usługi (-f na bieżąco)
```
Po ok. 60 s usługi są zarejestrowane w Eurece, a bramka ma ich adresy.

| Co | Adres |
|---|---|
| Panel demonstracyjny (UI) | http://127.0.0.1:8081 |
| API przez bramkę | http://127.0.0.1:8080/api/... |
| Eureka | http://127.0.0.1:8761 |
| RabbitMQ (`guest` / `guest`) | http://127.0.0.1:15672 |

**Przykłady przez bramkę:**
```powershell
curl.exe -i http://127.0.0.1:8080/health
curl.exe -i http://127.0.0.1:8080/api/classes/C-001          # 200, X-Gateway: lab4, X-Cache: MISS, potem HIT
curl.exe -i http://127.0.0.1:8080/api/memberships/M-001
Invoke-RestMethod -Method Post http://127.0.0.1:8080/api/bookings -ContentType 'application/json' -Body '{"class_id":"C-001","membership_id":"M-001"}'
curl.exe -i -X POST http://127.0.0.1:8080/api/classes/consume-events
curl.exe -i http://127.0.0.1:8103/classes/C-001               # brak połączenia - port usługi nie jest opublikowany
```

**Panel UI** (`UI/index.html`, nginx): zakładki Karnety, Trenerzy i treningi, Zajęcia, Zapisy — każda operacja idzie przez bramkę; kafelki „Stan systemu” pokazują instancje z Eureki, `/health` bramki i stan kolejek; „Log żądań” pokazuje kod HTTP i nagłówki `X-Gateway`, `X-Cache`, `X-Event-Id`. Przycisk „Przetwórz zdarzenia z kolejki” wywołuje `consume-events`.

**Testy:**
```powershell
# jednostkowe - w katalogu każdej usługi, bez kontenerów (MemoryRedis, FakeEurekaClient, InMemoryEventBroker)
cd class-service
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
cd ..
# integracyjne - katalog główny, system uruchomiony w kontenerach
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tests\integration\requirements.txt
.\.venv\Scripts\python.exe -m pytest tests\integration -q
```
Oczekiwane wyniki: Membership `33 passed`, Trainer `67 passed`, Class `48 passed`, Booking `52 passed`, integracyjne `24 passed`.

**Zatrzymanie:**
```powershell
docker compose restart class-service   # restart pojedynczej usługi
docker compose down                    # stop, dane zostają na wolumenach
docker compose down -v                 # stop i usunięcie wolumenów (czyste bazy przy następnym starcie)
```

Alternatywnie (bez kontenerów usług, jak w LAB1–LAB5): `powershell -ExecutionPolicy Bypass -File .\start.ps1` — szczegóły w [docs/etapy-LAB1-LAB6.md](docs/etapy-LAB1-LAB6.md).

---

## 7. Wyniki weryfikacji i eksperymentów awarii (LAB1–LAB6)

Zbiorcze zestawienie; pełne tabele z godzinami i treścią odpowiedzi — w [docs/etapy-LAB1-LAB6.md](docs/etapy-LAB1-LAB6.md) i README usług.

| Eksperyment (etap) | Działanie | Rzeczywisty wynik | Wniosek |
|---|---|---|---|
| Walidacja i reguła biznesowa (LAB1, LAB4) | `POST /api/bookings` z `class_id: X-1`; drugi zapis tego samego karnetu; karnet `M-002` | `422 string_pattern_mismatch`; `409 Member already has an active booking for this class`; `409 Membership is not active (status 'expired')`; stan bez zmian | walidacja i reguły są w usługach, bramka przekazuje kod i treść bez zmian |
| Cache MISS → HIT i unieważnienie (LAB2, LAB4) | 2× `GET /api/memberships/M-003`; zapis i ponowny odczyt | `MISS` → `HIT`; po `suspend` / konsumpcji zdarzenia `MISS` z nowym stanem → `HIT` | cache-aside działa przez bramkę, zapis usuwa klucz po commicie |
| Awaria Redis (LAB2) | `docker stop lab2-redis`; `GET`, `PATCH`; `docker start` | `GET` → 200 `X-Cache: BYPASS`; `PATCH` → 200 (ostrzeżenie `Invalidation failed`); po starcie `MISS` | niedostępny cache nie blokuje API (timeout 0,3 s); możliwa stara wartość do końca TTL |
| Zatrzymana usługa zależna → 503 (LAB3, LAB4) | zatrzymanie Class / Membership; `POST /api/bookings` | `503 Class Service is unavailable` / `Membership Service is unavailable` z `X-Gateway`; Booking dalej czyta własne dane (200); po starciu usługi 201 po ok. 35–50 s | kontrolowane 503 zamiast błędu serwera; odświeżenie kopii rejestru trwa kilkadziesiąt sekund |
| Łańcuch dwóch wywołań i limit bramki (LAB4) | Trainer zatrzymany chwilę wcześniej; `POST /api/classes` | `504 Gateway Timeout` (rezerwacja + kompensacja > 5 s); po usunięciu Trainera z rejestru — od razu `503` | ograniczenie: suma timeoutów w usłudze przekracza `response-timeout` bramki |
| Brak trasy vs brak zasobu → 404 (LAB4) | `GET /api/classes/C-999`; `GET /api/internal-only`; `POST /api/trainers/T-001/reservations` | 404 `{"detail":"Class not found"}` z `X-Gateway`; 404 w formacie WebFlux bez `X-Gateway` | źródło 404 rozpoznaje się po treści i nagłówku; rezerwacje trenera są niedostępne z zewnątrz |
| Buforowanie przy wyłączonym konsumencie (LAB5) | `POST /api/bookings` → 201; zatrzymanie Class; restart; konsumpcja | kolejka `Ready: 1` przez cały czas awarii; po restarcie `consumed_messages: 1`, `Ready: 0`, `bookings_count` 2 → 3 | trwała kolejka przechowuje zdarzenie; producent nie zauważa awarii konsumenta |
| Duplikat `event_id` (LAB5) | 2× publikacja `evt-duplikat-001` w panelu RabbitMQ; konsumpcja | `consumed_messages: 2`, `unique_events_processed` 9 → 10, `bookings_count` 1 → 2 | idempotencja po `event_id` w `processed_events` |
| Niedostępny broker (LAB5) | `docker stop lab5-rabbitmq`; `POST /api/bookings`; konsumpcja; `docker start` | 503 i 503; liczba rezerwacji 14 przed i po (kompensacja); po starcie 201 z `X-Event-Id` i konsumpcja 200 | brak częściowego stanu; klient może ponowić |
| Start i rejestracja kontenerów (LAB6) | `docker compose up --build -d`, `docker compose ps`, panel Eureki | 8 kontenerów (infrastruktura `healthy`), 4 usługi `UP` pod nazwami `membership-service:8101` … `booking-service:8104`; kolejki obu konsumentów od razu po starcie | `depends_on: service_healthy`; healthcheck RabbitMQ sprawdza port AMQP, bo samo `ping` odpowiadało za wcześnie i usługi nie wiązały kolejek |
| Izolacja `expose` (LAB6) | `GET :8080/api/classes/C-001` i `GET :8103/classes/C-001` | 200 z `X-Gateway`; `curl: (7) Failed to connect to 127.0.0.1:8103` (analogicznie `:8101`) | jedynym wejściem do API jest bramka |
| Trwałość danych na wolumenie (LAB6) | `docker compose down`; `docker compose up -d`; odczyt | 5 rezerwacji przed i po; `C-003` nadal `bookings_count: 1`, karnet `M-003` istnieje; pierwszy odczyt `MISS` | SQLite na nazwanych wolumenach przetrwał usunięcie kontenerów; Redis (bez wolumenu) startuje pusty |
| Restart pojedynczego kontenera (LAB6) | `docker compose restart class-service` | `Application startup complete`; po ok. 30 s `GET` przez bramkę → 200; pozostałe kontenery bez restartu | usługa sama wraca do rejestru, reszta systemu działa bez przerwy |
| Testy automatyczne (LAB1–LAB6) | `pytest -q` w usługach; `pytest tests\integration -q` na kontenerach | 33 + 67 + 48 + 52 passed; integracyjne `24 passed` | testy jednostkowe bez infrastruktury, integracyjne przez bramkę na systemie w kontenerach |

### Zrzuty ekranu

![Panel Eureki — 4 usługi UP pod nazwami kontenerów](docs/img/eureka-up.png)

![Panel RabbitMQ — kolejki obu konsumentów, węzeł rabbit@rabbitmq](docs/img/rabbitmq-queues.png)

![docker compose ps i wynik testów integracyjnych](docs/img/docker-ps-pytest.png)

![Panel demonstracyjny UI](docs/img/ui-panel.png) 

### Ograniczenia

- Bramka jest pojedynczym punktem wejścia (jedna instancja), brak uwierzytelniania.
- Po zatrzymaniu lub restarcie usługi bramka i inne usługi przez ok. 30–50 s korzystają z nieaktualnej kopii rejestru (500 / 503).
- Sprawdzenie karnetu / zajęć i zapis nie są atomowe między usługami; dwa równoczesne zapisy na ostatnie miejsce mogą oba dostać `confirmed`.
- Publikacja zdarzenia nie jest w tej samej transakcji co zapis (brak *Transactional Outbox*); konsumpcja jest wyzwalana endpointem, a nie stałym konsumentem.
- Brak zdarzenia `BookingCancelled` — rezygnacja nie zmniejsza `bookings_count`.
- SQLite na wolumenie wystarcza dla jednej instancji usługi; skalowanie poziome wymagałoby serwera bazy (np. PostgreSQL).

---

## 8. Wykorzystana dokumentacja techniczna (EK_03) oraz deklaracja AI

| Źródło oficjalnej dokumentacji (wersja) | Rozwiązywany problem | Zastosowanie w kodzie / konfiguracji | Weryfikacja |
|---|---|---|---|
| [FastAPI — Handling Errors](https://fastapi.tiangolo.com/tutorial/handling-errors/), [Lifespan Events](https://fastapi.tiangolo.com/advanced/events/) | jednolite 404/409; start i stop bazy, Redis, klienta Eureki i wiązanie kolejki razem z aplikacją | `exception_handler(NotFound/Conflict)`; `lifespan` z `storage_lifespan`, `eureka_client.start()/stop()`, `bind_queue` | testy 404/409, `test_eureka_lifecycle.py`, test „kolejka wiązana przy starcie” |
| [Pydantic — Validators](https://docs.pydantic.dev/latest/concepts/validators/) (v2) | reguły wielopolowe (koniec po początku, czas trwania), format identyfikatorów | `@field_validator`, `@model_validator(mode="after")`, `Field(pattern=..., ge=..., le=...)` | testy 422 bez zmiany stanu |
| [SQLAlchemy — Session Basics: begin / commit / rollback](https://docs.sqlalchemy.org/en/20/orm/session_basics.html#framing-out-a-begin-commit-rollback-block) (2.0) | odrzucona operacja nie może zostawić częściowej zmiany; idempotencja konsumenta w jednej transakcji | `with self.sessions.begin() as db:` w repozytoriach; licznik + `processed_events` w jednej transakcji | testy rollback; scenariusz duplikatu |
| [redis-py — Connecting to Redis](https://redis.readthedocs.io/en/stable/connections.html) | niedostępny Redis nie może blokować API | `Redis.from_url(..., socket_timeout=0.3, retry=Retry(NoBackoff(), 0))`, `X-Cache: BYPASS` | `test_redis_outage_does_not_block_read_or_write`; `docker stop lab2-redis` → 200 `BYPASS` |
| [py-eureka-client](https://github.com/keijack/python-eureka-client) (0.13.3), [Eureka REST operations](https://github.com/Netflix/eureka/wiki/Eureka-REST-operations) | rejestracja usług Python i wywołanie po nazwie logicznej | `EurekaClient(..., strict_service_error_policy=False)`, `do_service(nazwa, ścieżka, timeout=3)` | panel Eureki; scenariusze 404/502/503 |
| [Spring Cloud Gateway — Path predicate, StripPrefix, HTTP timeouts](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/gatewayfilter-factories/stripprefix-factory.html) (Spring Cloud 2025.1.3) | jawne trasy `lb://`, ukrycie rezerwacji trenera, limity czasu | trasy w `application.yml`, `StripPrefix=1`, `connect-timeout: 1000`, `response-timeout: 5s` | testy integracyjne (404 bramki bez `X-Gateway`), scenariusz 504 |
| [RabbitMQ — Consumer Acknowledgements and Publisher Confirms](https://www.rabbitmq.com/docs/confirms), [Reliability Guide](https://www.rabbitmq.com/docs/reliability), [Tutorial Topics (pika)](https://www.rabbitmq.com/tutorials/tutorial-five-python) (3.13) | wiadomość nie może zniknąć przed zapisem; ponowne dostarczenie; routing po kluczu | `topic` `pawoom.events`, `durable`, persistent, `basic_get(auto_ack=False)`, `basic_ack` po commicie, `basic_nack(requeue=True)`, kompensacja przy braku brokera | scenariusze duplikatu, zatrzymanego konsumenta i brokera |
| [Docker — Multi-stage builds](https://docs.docker.com/build/building/multi-stage/), [Compose — startup order / healthcheck](https://docs.docker.com/compose/how-tos/startup-order/), [Compose — Networking](https://docs.docker.com/compose/how-tos/networking/), [Persisting container data](https://docs.docker.com/get-started/docker-concepts/running-containers/persisting-container-data/) | lekkie obrazy Java; kolejność startu; adresy w sieci Compose; trwałość SQLite | `FROM maven ... AS build` → `eclipse-temurin:21-jre-alpine`; `healthcheck` + `depends_on: service_healthy`; `INSTANCE_HOST`, `expose`; nazwane wolumeny `/data` | `docker compose ps` (`healthy`), izolacja portów, trwałość po `down`/`up -d` |

**Deklaracja AI:** w projekcie korzystano z Claude (Anthropic) — szkice fragmentów kodu usług, klientów Eureki i RabbitMQ, testów, plików `Dockerfile` / `compose.yaml` oraz dokumentacji. Każdy fragment został przez autorów przeczytany, omówiony i zweryfikowany: uruchomienie testów jednostkowych i integracyjnych, ręczne scenariusze na prawdziwej Eurece, Redis, bramce i RabbitMQ (tabele w sekcji 7 i w [docs/etapy-LAB1-LAB6.md](docs/etapy-LAB1-LAB6.md)), porównanie z instrukcjami laboratoriów i dokumentacją z tabeli powyżej. Poprawki wynikające z obserwacji (np. healthcheck RabbitMQ, mapowanie timeoutów bramki) wprowadzono po analizie logów.
