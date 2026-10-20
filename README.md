# 📡 New Business Webinar Radar

Lokalna aplikacja, która **sama, co tydzień (domyślnie w poniedziałek o 9:00)** szuka webinarów
**w całym internecie** dla wybranych **nisz** (wyszukiwarka Claude znajduje strony wydarzeń, a **scrapling**
je pobiera), a do tego przegląda strony Twoich firm docelowych i agregator Eventbrite, wyciąga webinary i konferencje, ocenia ich wartość dla działu New Business i pokazuje wszystko
w dashboardzie Streamlit. Poza harmonogramem szukasz przyciskiem **„🔍 Szukaj teraz”**.
Cel domyślny: **10 trafnych webinarów miesięcznie** (zmienisz w Ustawieniach).

```
web_discovery.py (wyszukiwarka) → scraper.py (scrapling) → processor.py (Claude Haiku → ekstrakcja, Claude Sonnet → ocena NB) → SQLite → dashboard.py
          ▲                                                                                       ▲
          └──── run_agent.py --if-needed (co tydzień pon. 9:00 + nadrabianie) / „🔍 Szukaj teraz” ────┘
```

---

## 1. Instalacja krok po kroku

### Windows 10/11

1. **Python 3.11+** — jeśli go nie masz, `INSTALUJ.bat` sam zaproponuje instalację Pythona 3.13
   (przez `winget`, bez uprawnień administratora). Jeśli instalujesz ręcznie z <https://www.python.org/downloads/>,
   **uruchom pobrany instalator** i zaznacz **„Add python.exe to PATH”** (radar i tak znajdzie Pythona poza PATH).
2. Pobierz projekt (zielony przycisk *Code → Download ZIP* na GitHubie i rozpakuj, np. do
   `C:\Users\<Ty>\webinar-radar`) albo `git clone`.
3. **Dwuklik na `INSTALUJ.bat`** (albo w PowerShellu w tym katalogu: `py install.py`).
   Po instalacji dashboard otworzy się sam. Ponowne uruchomienie `INSTALUJ.bat` jest bezpieczne
   (np. po aktualizacji kodu — dociągnie zależności, nie nadpisze klucza ani bazy). Instalator:
   - tworzy `.venv` i instaluje zależności (`requirements.txt`, wersje przypięte),
   - kopiuje `.env.example` → `.env` i **prosi o wklejenie klucza API** (znaki nie są widoczne),
   - tworzy bazę `webinars.db`,
   - wykonuje test `run_agent.py --dry-run` (bez internetu i bez kosztów),
   - pyta, czy zarejestrować **harmonogram** (szukanie co tydzień w poniedziałek o 9:00 + nadrabianie
     przy logowaniu/odblokowaniu) i czy wybudzać komputer z uśpienia (domyślnie nie),
   - tworzy skrót **„Webinar Radar”** na pulpicie (otwiera dashboard).
4. Uzupełnij w `config.py` opis **`NB_PROFILE`** (co sprzedajecie i komu) — od tego zależy jakość
   ocen New Business. Firmy i nisze dodajesz w dashboardzie (punkt 3).

> Jeśli PowerShell blokuje skrypty, instalator sam wywołuje je z `-ExecutionPolicy Bypass`
> (tylko dla tego jednego polecenia; ustawień systemu nie zmienia).

### macOS / Linux

```bash
python3 install.py
```
Harmonogram: macOS — `launchd` (`~/Library/LaunchAgents/pl.webinarradar.agent.plist`),
Linux — `systemd --user` timer (`webinar-radar.timer`). Dashboard: `./start_dashboard.sh`.

---

## 2. Plik `.env` (klucz API)

Klucz pobierasz z <https://console.anthropic.com/settings/keys>. W pliku `.env` (obok `run_agent.py`):

```
ANTHROPIC_API_KEY=sk-ant-...
```

`.env` jest w `.gitignore` — nigdy nie trafia do repozytorium. Zamiast pliku możesz ustawić zmienną
środowiskową `ANTHROPIC_API_KEY`. Bez klucza przebieg kończy się statusem „błąd” (widocznym w dashboardzie).

---

## 3. Firmy, nisze i ustawienia (dashboard → ⚙️ Ustawienia)

### 🎯 Firmy (klienci docelowi)
- **➕ Dodaj firmę**: wystarczy **sama nazwa**. Firma od razu jest szukana w agregatorach po nazwie
  (Eventbrite, Meetup), a radar rozpoznaje ją w wydarzeniach (organizator, partner, prelegent).
- Jeśli nie podasz strony WWW, zaznaczona opcja **„Znajdź ją automatycznie”** uruchamia Claude
  z wyszukiwarką internetową, który znajduje podstronę wydarzeń firmy (koszt: kilka centów, jednorazowo).
  Dostajesz podpowiedź **✅ Użyj / ✖ Pomiń** — nic nie zapisuje się bez Twojej zgody.
  Dla firm dodanych wcześniej bez strony jest przycisk **🔎 Znajdź stronę**.
- Tabela pod formularzem: edycja (kliknij komórkę), wyłączenie (*Aktywna*), usuwanie (zaznacz wiersz → kosz)
  i **💾 Zapisz zmiany w firmach**. *Strony WWW*: najlepiej podstrona z wydarzeniami (np. `https://firma.pl/wydarzenia/`);
  przy stronie głównej radar sam szuka linków „webinar / wydarzenia / event” (maks. 3). *LinkedIn* nie jest
  skanowany (regulamin) — to link do ręcznego sprawdzenia.
- Przełącznik **„Szukaj firm w agregatorach po nazwie”** (Cele i źródła) wyłącza zapytania z nazwami firm.

### 🏷️ Nisze (tematyka)
- **➕ Dodaj niszę**: nazwa (np. *Fintech*) + opcjonalne **słowa kluczowe** po przecinku
  (np. *płatności, BLIK, bankowość cyfrowa*). Nazwa niszy jest zapytaniem w agregatorach, a słowa kluczowe
  pomagają rozpoznać temat wydarzenia — polska odmiana się liczy („płatności” znajdzie „płatnościach”).
  Puste słowa = szukaj po samej nazwie.
- **Typ niszy**:
  - **Temat** (technologia: IT, AI, Cloud, HR, Cybersecurity, Data…) — wystarczy, żeby wydarzenie było trafne.
  - **Branża klientów** (np. **Bankowość**, **Ubezpieczenia**) — radar szuka wydarzeń z tej branży, ale trafne
    są tylko te, które dotyczą też technologii (np. „AI w likwidacji szkód” ✅, „Kredyty hipoteczne 2027” ❌).
    Na kartach wydarzeń branże mają niebieską odznakę 🏦, a w panelu bocznym można po nich filtrować.
- Tabela nisz: włącz/wyłącz, zmień typ i słowa, usuń → **💾 Zapisz zmiany w niszach**. Domyślne nisze:
  tematy IT, AI, Cloud, HR, Cybersecurity, Data oraz branże **Bankowość**, **Ubezpieczenia** i **Energetyka**
  (z gotowymi słowami kluczowymi, np. „KNF, PSD2, open banking” / „insurtech, likwidacja szkód, reasekuracja”).

Po dodaniu firmy albo niszy pojawia się przycisk **„🔍 Szukaj teraz: …”**, który od razu szuka tylko dla niej.

### ⏰ Automatyczne szukanie
- **Jak często**: *co tydzień* (domyślnie) albo *codziennie*; **dzień tygodnia** (domyślnie poniedziałek).
  Godzina: 9:00. Zmiana działa od razu — nie trzeba ponownie instalować zadania w Windows.

### 🎯 Cele i źródła
- **cel miesięczny**, **minimalna ocena NB** (domyślny filtr), **aktywne agregatory**,
  **szukanie w całym internecie**, **szukanie firm w agregatorach**, **powiadomienie systemowe** po przebiegu.

### 🌐 Skąd radar bierze wydarzenia
1. **Cały internet (domyślnie włączone)** — dla każdej aktywnej niszy wyszukiwarka Claude wykonuje kilka zapytań
   (PL/EN), m.in. w Crossweb, Eventbrite, ClickMeeting, Meetup i na stronach organizatorów, i zwraca od razu
   **gotowe wydarzenia** (tytuł, termin, organizator, prelegenci, link) na najbliższe 60 dni.
2. **LinkedIn (domyślnie włączone)** — osobne zapytania wyszukiwarki tylko w `linkedin.com`: publiczne
   **LinkedIn Events** i zapowiedzi **LinkedIn Live**. Radar nie loguje się do LinkedIna i go nie scrapuje — bierze
   dane z wyników wyszukiwania i link do wydarzenia. Widać tylko wydarzenia publiczne (zaindeksowane).
3. **Strony Twoich firm** — pobierane przez scrapling (z respektowaniem `robots.txt`).
4. **Agregator Eventbrite** — zapytania z nazwami nisz i firm (scrapling).

**Tylko nadchodzące webinary** (domyślnie):
- przełącznik **„Tylko webinary”** — zapisywane są wyłącznie webinary (online na żywo: webinar, webcast, LinkedIn
  Live); konferencje, warsztaty, szkolenia i meetupy stacjonarne są pomijane,
- nowe wydarzenia, które już się odbyły, nie są zapisywane; z internetu i agregatorów wymagana jest data **z rokiem**
  (data bez roku zwykle pochodzi ze starej strony archiwalnej),
- minione wydarzenia są w dashboardzie ukryte (wybierz „Minione” w filtrze „Status czasowy”, żeby je zobaczyć),
- **🧹 Wyczyść wydarzenia** (na dole Ustawień) usuwa dotychczas znalezione wydarzenia — firmy, nisze i ustawienia
  zostają; kolejne „🔍 Szukaj teraz” zbiera wszystko od nowa według aktualnych zasad.

Crossweb i Meetup jako agregatory są domyślnie wyłączone (Crossweb odrzuca automaty, `robots.txt` Meetupu
zabrania automatycznego wyszukiwania) — ich wydarzenia i tak przychodzą przez wyszukiwarkę internetową.
W nagłówku dashboardu linia 🌐 pokazuje wynik ostatniego szukania, np. *„Internet: 18 wyszukiwań,
47 wydarzeń znalezionych (Internet: 35, LinkedIn: 12), 41 zapisanych”*, a „Szczegóły ostatniego przebiegu”
— ile pominięto (minione, nie-webinary, bez daty z rokiem).

Zmiany w firmach i niszach obowiązują od następnego szukania. Dane startowe (`config.py → COMPANIES`,
`TOPICS`, `DEFAULT_NICHE_KEYWORDS`, `DEFAULT_INDUSTRY_NICHES`) są wczytywane tylko raz — potem źródłem prawdy jest baza.

**Kiedy wydarzenie jest „trafne”?** Gdy dotyczy **aktywnej niszy-tematu** (branża sama nie wystarcza)
**lub** jedna z Twoich firm jest organizatorem, partnerem albo prelegentem. Nietrafne są w bazie, ale domyślnie ukryte
(przełącznik „Pokaż też nietrafne”) i nie są oceniane przez model.

**Licznik „X / 10”** liczy trafne wydarzenia **znalezione w bieżącym miesiącu kalendarzowym**
(data pierwszego wykrycia, czas warszawski).

---

## 4. Tryb `--dry-run` (demo bez internetu i kosztów)

```powershell
.venv\Scripts\python.exe run_agent.py --dry-run
start_dashboard.bat demo
```

`--dry-run` zamiast internetu i API używa plików z `tests/fixtures/` (daty w fixture'ach są względne,
więc demo zawsze ma wydarzenia „dziś”, „w tym tygodniu”, minione i bez daty; jedno źródło celowo
symuluje awarię). Dane trafiają do **osobnej bazy `webinars_demo.db`**, żeby fikcyjne wydarzenia
nie zmieszały się z prawdziwymi.

Inne przydatne opcje:

| Polecenie | Działanie |
|---|---|
| `run_agent.py` | pełny przebieg teraz |
| `run_agent.py --company Comarch` | tylko jedna firma (jej strony + agregatory po nazwie) |
| `run_agent.py --niche Fintech` | tylko jedna nisza (agregatory) |
| `run_agent.py --if-needed` | tylko jeśli od ostatniego terminu (domyślnie pon. 9:00) nie było udanego pełnego przebiegu (tak wywołuje harmonogram) |
| `run_agent.py --force` | ręcznie, niezależnie od `--if-needed` (tak wywołuje „🔍 Szukaj teraz”) |

---

## 5. Dashboard

- **Windows:** dwuklik na skrócie „Webinar Radar” na pulpicie albo `start_dashboard.bat`.
- **macOS/Linux:** `./start_dashboard.sh`.

Przeglądarka otworzy się na <http://localhost:8501>. Dashboard nie musi być włączony w czasie
automatycznego szukania — przebieg działa niezależnie, a dashboard tylko czyta bazę.

Zakładki: 🔥 Dzisiaj · 🆕 Nowe · 🔄 Zmiany · 📅 Najbliższe 7 dni · 🗓️ Wszystkie nadchodzące ·
🎤 Udział klientów jako prelegentów · ❓ Zapowiedzi bez daty · 📚 Historia firmy · ⚙️ Ustawienia. Filtry w panelu bocznym działają we wszystkich
zakładkach. Na górze każdej zakładki jest **„🔍 Szukaj teraz”** z wyborem zakresu (*Wszystko*,
*Firma: …*, *Nisza: …*) — szuka w tle poza harmonogramem i pokazuje postęp. Szukanie zawężone do firmy
lub niszy nie zastępuje cotygodniowego pełnego przebiegu.

---

## 6. Harmonogram i nadrabianie zaległości

Zadanie systemowe tylko **sprawdza**, czy szukanie jest należne (codziennie o 9:00, co godzinę do 21:00,
przy logowaniu i odblokowaniu) — te sprawdzenia kończą się od razu i nic nie kosztują. O tym, czy szukać,
decyduje `run_agent.py --if-needed`: **raz na cykl** (domyślnie tydzień od poniedziałku 9:00, czas warszawski),
a pominięty termin nadrabia przy najbliższej okazji.

| Sytuacja (ustawienie: co tydzień, poniedziałek) | Co się dzieje |
|---|---|
| Komputer włączony w poniedziałek o 9:00 | szukanie o 9:00 |
| W poniedziałek komputer wyłączony, włączasz we wtorek | szukanie ~2 min po zalogowaniu we wtorek |
| Komputer uśpiony o 9:00, wybudzasz o 10:30 | szukanie po wybudzeniu/odblokowaniu |
| W poniedziałek o 9:00 brak internetu | wszystkie źródła niedostępne → status „błąd” → ponowienie co godzinę (do 21:00) i przy odblokowaniu |
| Wtorek–niedziela po udanym szukaniu | nic — następne w kolejny poniedziałek |
| Klikasz „🔍 Szukaj teraz” w środę | szuka od razu; nie zmienia terminu cotygodniowego (pełne „Wszystko” liczy się jako przebieg tego tygodnia) |

Częstotliwość (*co tydzień* / *codziennie*) i dzień tygodnia zmieniasz w **⚙️ Ustawienia → Automatyczne szukanie**.

**Windows — szczegóły zadania „WebinarRadar”:** wyzwalacze *codziennie 9:00 (powtarzaj co 1 h przez 12 h)*,
*przy logowaniu*, *przy odblokowaniu*; „uruchom jak najszybciej po pominięciu zaplanowanego startu”;
dozwolone na baterii; tylko gdy użytkownik jest zalogowany (bez zapisywania hasła); program
`.venv\Scripts\pythonw.exe` (bez okna konsoli). Godzina 9:00 w wyzwalaczu jest w strefie systemowej Windows.

### Sprawdzenie harmonogramu

- dashboard → ⚙️ Ustawienia → **Automatyczne szukanie** (zadanie zarejestrowane?, ostatni i następny przebieg),
- Windows: `taskschd.msc` → *Biblioteka Harmonogramu zadań* → **WebinarRadar**, albo
  ```powershell
  Get-ScheduledTask WebinarRadar | Get-ScheduledTaskInfo
  ```
- macOS: `launchctl print gui/$(id -u)/pl.webinarradar.agent`
- Linux: `systemctl --user list-timers webinar-radar.timer`

### Ponowna rejestracja / usunięcie

```powershell
powershell -ExecutionPolicy Bypass -File scheduler\install_windows.ps1            # [-WakeToRun]
powershell -ExecutionPolicy Bypass -File scheduler\uninstall_windows.ps1
```
```bash
bash scheduler/install_macos.sh    # / uninstall_macos.sh
bash scheduler/install_linux.sh    # / uninstall_linux.sh   (alternatywa: cron — patrz komentarz w skrypcie)
```
Usunięcie harmonogramu nie usuwa bazy ani ustawień.

---

## 7. Koszty

Przy szukaniu co tydzień: **ok. 2–4 USD miesięcznie** (cel ≤ 3–5 USD). Największa pozycja to wyszukiwanie
w internecie: ok. $0.05–0.15 na aktywną niszę za przebieg + ok. $0.03–0.06 za LinkedIn (9 nisz × 4 tygodnie ≈ $3–6).
Mniej aktywnych nisz albo wyłączenie LinkedIna obniża koszt. Mniej nisz albo
wyłączenie „Szukaj w całym internecie” obniża koszt; „🔎 Znajdź stronę” to kilka centów jednorazowo. Jak to osiągamy:

- strona, której treść się nie zmieniła (hash oczyszczonego tekstu), **nie jest wysyłana do modelu**,
- strony z danymi strukturalnymi `schema.org/Event` (JSON-LD) są czytane w kodzie — bez modelu,
- do modelu idzie czysty tekst (bez menu, stopek, skryptów); pojedyncze zapytanie < 100 tys. tokenów,
- ekstrakcja: `claude-haiku-5-5`; ocena New Business: `claude-sonnet-5-5` **tylko dla trafnych, nowych
  lub zmienionych** wydarzeń, wsadowo (do 10 wydarzeń w jednym zapytaniu), obie z `effort=low`,
- limit `MAX_API_CALLS_PER_RUN = 150` wywołań na przebieg (reszta czeka na następny przebieg),
- liczba wywołań, tokeny i szacowany koszt każdego przebiegu oraz każdego szukania strony firmy
  → ⚙️ Ustawienia → **Koszty API**.

Ocena Sonnetem ma włączony mechanizm *server-side fallback*: jeśli model odmówi odpowiedzi z powodów
bezpieczeństwa, API samo ponowi zapytanie na modelu zapasowym.

---

## 8. Rozwiązywanie problemów

Wszystkie przebiegi (także z harmonogramu) logują się do **`logs/agent.log`** (rotacja 5 × 1 MB).

| Problem | Co zrobić |
|---|---|
| **INSTALUJ.bat: „Nie znaleziono Pythona”** | Odpowiedz **T** na pytanie o automatyczną instalację. Bez `winget`: uruchom instalator z python.org (nie tylko pobierz), potem ponownie `INSTALUJ.bat`. |
| **INSTALUJ.bat: „Brak plików projektu”** | ZIP nie jest rozpakowany: prawy klik na `.zip` → *Wyodrębnij wszystkie* i uruchom `INSTALUJ.bat` z nowego folderu. |
| **Instalacja kończy się błędem** | Pełny zapis jest w **`logs\install.log`** (bez klucza API) — tam szukaj przyczyny albo wklej go do zgłoszenia. |
| **Komputer był uśpiony / wyłączony w dniu szukania** | Nic — szukanie nadrobi się po zalogowaniu/odblokowaniu (sekcja 6). Chcesz punktualnie? Zarejestruj z `-WakeToRun`. |
| **Brak internetu** | Przebieg kończy się statusem „błąd” i zostanie ponowiony (co godzinę do 21:00, przy odblokowaniu). Częściowe awarie źródeł widać w nagłówku dashboardu. |
| **Źródło niedostępne / HTTP 403** | Serwis blokuje automaty — źródło dostaje status błędu, reszta przebiegu działa. Radar celowo nie obchodzi takich blokad. Wydarzenia z tego serwisu często i tak trafią do radaru z innych stron znalezionych w internecie. |
| **„Zablokowane przez robots.txt”** | Strona zabrania automatycznego pobierania — radar to respektuje. Podaj inną podstronę lub sprawdzaj ręcznie. |
| **Zmieniła się struktura strony** | Ekstrakcja oparta jest na tekście, więc zwykle działa dalej. Dla agregatorów popraw `content_selector` / `link_selector` w `config.py → AGGREGATORS` (F12 w przeglądarce). Strony generowane w całości przez JavaScript nie są obsługiwane — podaj adres podstrony z treścią lub wyłącz źródło. |
| **Brak wydarzeń z firmy** | Wskaż podstronę z wydarzeniami zamiast strony głównej albo użyj **🔎 Znajdź stronę** (Ustawienia → Firmy). |
| **„Znajdź stronę” nic nie znalazł** | Firma i tak jest szukana w agregatorach po nazwie; adres możesz wpisać ręcznie w tabeli firm. |
| **„Brak ANTHROPIC_API_KEY” / „Nieprawidłowy klucz API”** | Uzupełnij `.env` (sekcja 2). |
| **Przebieg „w toku” od dawna** | Proces został przerwany (np. wyłączenie komputera). Następny przebieg uruchomi się normalnie — blokada `run.lock` zwalnia się automatycznie. |
| **Dashboard nie startuje** | Uruchom `start_dashboard.bat` z terminala i przeczytaj komunikat; port 8501 zajęty → Streamlit użyje 8502. |

---

## 9. Testy

```powershell
.venv\Scripts\python.exe -m pytest
```
Testy obejmują statusy czasowe (północ, zmiana czasu letni/zimowy), konwersję stref, deduplikację,
wykrywanie zmian, regułę trafności, logikę `--if-needed`, blokadę, pomijanie niezmienionych stron,
parsowanie odpowiedzi modelu (poprawny i błędny JSON), pełny `--dry-run` oraz dashboard na pustej
i wypełnionej bazie (`streamlit.testing`).

---

## 10. Struktura

```
config.py         konfiguracja i dane startowe (COMPANIES, AGGREGATORS, TOPICS, NB_PROFILE, statusy, modele, limity)
dates.py          daty PL/EN, strefy czasowe, statusy czasowe (w kodzie, nie w modelu)
costs.py          cennik modeli, licznik wywołań i kosztu
database.py       SQLite (WAL): events, event_changes, runs, source_status, target_clients, niches, settings,
                  page_hashes, api_usage (+ automatyczna migracja starszej bazy)
scraper.py        scrapling Fetcher, robots.txt, opóźnienia, czyszczenie HTML, JSON-LD, hash treści
processor.py      Claude (structured outputs + Pydantic), dedup, zmiany, trafność, ocena NB
run_agent.py      orkiestrator (--dry-run, --company, --niche, --if-needed, --force), blokada, logi
company_finder.py szukanie podstrony wydarzeń firmy (Claude + wyszukiwarka), podpowiedź do zatwierdzenia
web_discovery.py  szukanie webinarów dla nisz w całym internecie (gotowe wydarzenia z wyników wyszukiwania)
web_search.py     wspólne wywołanie Claude z wyszukiwarką internetową (pause_turn, koszty)
dashboard.py      Streamlit
install.py        jednorazowa instalacja (log: logs/install.log)
INSTALUJ.bat      instalacja dwuklikiem (tools/instaluj.ps1: szuka/instaluje Pythona, uruchamia install.py)
scheduler/        install_/uninstall_ windows.ps1 · macos.sh · linux.sh, status.py
start_dashboard.bat / .sh
tests/ + tests/fixtures/
```

### Uwagi projektowe

- **Daty i strefy** liczone są w kodzie (`zoneinfo` + `dateutil` z obsługą polskich nazw miesięcy).
  Brak strefy → Europe/Warsaw i flaga „strefa założona”; brak godziny → karta pokazuje „godzina nieznana”.
- **Deduplikacja:** klucz z kanonicznego linku do zapisów (bez `utm_*` itp.), a gdy go brak — z firmy, tytułu
  i daty. Dodatkowo to samo wydarzenie z innego źródła (ten sam tytuł i dzień) jest scalane, a link
  dopisywany do źródeł.
- **Zmiany** (data, godzina, prowadzący, link do zapisów) trafiają do `event_changes`; brak informacji
  w jednym ze źródeł nie jest traktowany jako zmiana.
- **„Udział klientów jako prelegentów”** pokazuje klienta docelowego wymienionego wśród prowadzących lub
  w opisie **cudzego** wydarzenia (własne wydarzenia klienta są i tak trafne, ale nie zaśmiecają tej zakładki).
- **Scrapling 0.5** udostępnia zwykły `Fetcher` (HTTP) i tryb „stealth”. Radar używa wyłącznie zwykłego
  `Fetcher` z własnym User-Agentem — bez podszywania się pod przeglądarkę i obchodzenia zabezpieczeń.
