"""Konfiguracja New Business Webinar Radar.

Wartości tutaj są **domyślnymi danymi startowymi**. Po pierwszym uruchomieniu źródłem prawdy
dla klientów docelowych, branż, celu miesięcznego i agregatorów są tabele `target_clients`
i `settings` w bazie (edytowalne w zakładce ⚙️ Ustawienia dashboardu).
"""

from __future__ import annotations

import os
from pathlib import Path

# --- Ścieżki -------------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("WEBINAR_RADAR_DB", BASE_DIR / "webinars.db"))
# `--dry-run` pisze do osobnej bazy demo, żeby fikcyjne wydarzenia nie trafiły do prawdziwych danych.
DEMO_DB_PATH = Path(os.environ.get("WEBINAR_RADAR_DEMO_DB", BASE_DIR / "webinars_demo.db"))
LOG_DIR = Path(os.environ.get("WEBINAR_RADAR_LOG_DIR", BASE_DIR / "logs"))
LOG_FILE = LOG_DIR / "agent.log"
LOCK_PATH = Path(os.environ.get("WEBINAR_RADAR_LOCK", BASE_DIR / "run.lock"))
FIXTURES_DIR = BASE_DIR / "tests" / "fixtures"

# --- Czas ------------------------------------------------------------------------------------

TIMEZONE = "Europe/Warsaw"
RUN_HOUR = 9
UPCOMING_DAYS = 7
HISTORY_DAYS = 90
MONTHLY_TARGET = 10
CHANGES_WINDOW_DAYS = 7  # flaga „zmienione”: wpis w event_changes z ostatnich N dni

# --- Klienci docelowi (dane startowe) -----------------------------------------------------
# W `strony_www` najlepiej podawać podstronę z wydarzeniami/webinarami. Jeśli podasz stronę
# główną, scraper spróbuje znaleźć takie podstrony (1 poziom linków, patrz DISCOVERY_*).

COMPANIES: list[dict] = [
    # TODO: uzupełnij — przykładowe dane, zweryfikuj adresy podstron z wydarzeniami
    {
        "nazwa": "Comarch",
        "strony_www": ["https://www.comarch.pl/"],
        "linkedin_url": "https://www.linkedin.com/company/comarch/",
        "kategorie": ["IT", "Cloud", "Data"],
    },
    # TODO: uzupełnij
    {
        "nazwa": "Asseco Poland",
        "strony_www": ["https://pl.asseco.com/"],
        "linkedin_url": "https://www.linkedin.com/company/asseco-poland/",
        "kategorie": ["IT", "Cybersecurity"],
    },
    # TODO: uzupełnij
    {
        "nazwa": "Microsoft",
        "strony_www": ["https://www.microsoft.com/pl-pl/events"],
        "linkedin_url": "https://www.linkedin.com/company/microsoft/",
        "kategorie": ["AI", "Cloud"],
    },
]

# --- Agregatory ------------------------------------------------------------------------------
# `search_url` może zawierać `{query}` — wtedy jest pobierany osobno dla każdej wybranej branży.
# `content_selector` zawęża tekst wysyłany do modelu (mniej tokenów); pusty = cała strona.
# `link_selector` wskazuje linki do pojedynczych wydarzeń — tylko ich adresy trafiają do tekstu dla
# modelu (reszta linków jako sam tekst), żeby model mógł podać link do zapisów.
# TODO: selektory sprawdź w przeglądarce (F12) — strony zmieniają strukturę.

AGGREGATORS: list[dict] = [
    {
        "nazwa": "Crossweb",
        "search_url": "https://crossweb.pl/wydarzenia/",
        "content_selector": "main",
        "link_selector": "a[href*='/event/']",
        "aktywny": True,
    },
    {
        "nazwa": "Eventbrite",
        "search_url": "https://www.eventbrite.pl/d/poland/{query}--events/",
        "content_selector": "main",
        "link_selector": "a[href*='/e/']",
        "aktywny": True,
    },
    {
        "nazwa": "Meetup",
        "search_url": "https://www.meetup.com/find/?keywords={query}&location=pl--Warszawa&source=EVENTS",
        "content_selector": "main",
        "link_selector": "a[href*='/events/']",
        "aktywny": True,
    },
    {
        "nazwa": "Konferencje Bankowe",
        "search_url": "https://www.konferencjebankowe.pl/",
        "content_selector": "main",
        "link_selector": "a[href*='konferencj']",
        "aktywny": True,
    },
]

# --- Tematyka i profil NB ------------------------------------------------------------------

TOPICS = ["IT", "AI", "Cloud", "HR", "Cybersecurity", "Data"]

# Słowa używane w zapytaniach do agregatorów dla danej branży (własne branże → sama nazwa).
TOPIC_QUERIES = {
    "IT": "it",
    "AI": "sztuczna inteligencja",
    "Cloud": "cloud",
    "HR": "hr",
    "Cybersecurity": "cyberbezpieczenstwo",
    "Data": "data",
}

# TODO: uzupełnij — co sprzedajemy, komu, jakie problemy klientów rozwiązujemy.
NB_PROFILE = """\
Jesteśmy firmą IT (software house / integrator). Sprzedajemy: projekty wytwarzania
oprogramowania, migracje do chmury, wdrożenia AI/analityki danych i outsourcing zespołów IT.
Klienci: średnie i duże firmy w Polsce (bankowość, ubezpieczenia, retail, produkcja, sektor publiczny).
Decydenci: CIO, CTO, CDO, dyrektorzy IT i transformacji cyfrowej, HR (outsourcing zespołów).
Szukamy wydarzeń, gdzie możemy poznać decydentów lub zdobyć pretekst do rozmowy handlowej.
"""

# --- Statusy i flagi (jedno miejsce prawdy) ------------------------------------------------

STATUS_DZISIAJ = "dzisiaj"
STATUS_NAJBLIZSZE = "najblizsze_7_dni"
STATUS_POZNIEJ = "pozniej"
STATUS_BRAK_DATY = "brak_daty"
STATUS_MINIONE = "minione"
TIME_STATUSES = [STATUS_DZISIAJ, STATUS_NAJBLIZSZE, STATUS_POZNIEJ, STATUS_BRAK_DATY, STATUS_MINIONE]
TIME_STATUS_LABELS = {
    STATUS_DZISIAJ: "Dzisiaj",
    STATUS_NAJBLIZSZE: "Najbliższe 7 dni",
    STATUS_POZNIEJ: "Później",
    STATUS_BRAK_DATY: "Brak daty",
    STATUS_MINIONE: "Minione",
}

FLAG_NOWE = "nowe"
FLAG_ZMIENIONE = "zmienione"
FLAG_KLIENT_PRELEGENTEM = "klient_prelegentem"
FLAG_TRAFNE = "trafne"

ROLE_ORGANIZATOR = "organizator"
ROLE_PARTNER = "partner"
ROLE_PRELEGENT = "prelegent"
ROLES = [ROLE_ORGANIZATOR, ROLE_PARTNER, ROLE_PRELEGENT]

RUN_RUNNING = "w_toku"
RUN_OK = "ok"
RUN_PARTIAL = "częściowy"
RUN_ERROR = "błąd"
RUN_SUCCESS_STATUSES = (RUN_OK, RUN_PARTIAL)

TRIGGER_SCHEDULE = "harmonogram"
TRIGGER_MANUAL = "ręczny"
TRIGGER_DRY_RUN = "dry-run"

# Pola, których zmiana trafia do event_changes („data” i „godzina” liczone z data_start w Warsaw).
TRACKED_FIELDS = ["data", "godzina", "prowadzacy", "link_zapisy"]
FIELD_LABELS = {"data": "Data", "godzina": "Godzina", "prowadzacy": "Prowadzący", "link_zapisy": "Link do zapisów"}

# --- Ustawienia w bazie (klucze tabeli `settings`) -----------------------------------------

SETTING_TOPICS = "branze"
SETTING_MONTHLY_TARGET = "monthly_target"
SETTING_MIN_NB = "min_ocena_nb"
SETTING_AGGREGATORS = "aktywne_agregatory"
SETTING_NOTIFICATIONS = "powiadomienia"

DEFAULT_SETTINGS = {
    SETTING_TOPICS: list(TOPICS),
    SETTING_MONTHLY_TARGET: MONTHLY_TARGET,
    SETTING_MIN_NB: 0,
    SETTING_AGGREGATORS: [a["nazwa"] for a in AGGREGATORS if a.get("aktywny", True)],
    SETTING_NOTIFICATIONS: False,
}

# --- Modele i limity kosztów ---------------------------------------------------------------

MODEL_EXTRACT = "claude-haiku-5-5"
MODEL_SCORE = "claude-sonnet-5-5"
EFFORT_EXTRACT = "low"
EFFORT_SCORE = "low"
MAX_TOKENS_EXTRACT = 8000
MAX_TOKENS_SCORE = 8000
MAX_API_CALLS_PER_RUN = 150
SCORE_BATCH_SIZE = 10

# Pojedyncze zapytanie < 100 tys. tokenów. Liczymy ostrożnie ~3 znaki/token (polski tekst),
# więc 60 tys. znaków ≈ 20–30 tys. tokenów + prompt. Dłuższe strony są dzielone na fragmenty.
MAX_CHARS_PER_CHUNK = 60_000
MAX_CHUNKS_PER_PAGE = 3

# --- Scraper ---------------------------------------------------------------------------------

USER_AGENT = "WebinarRadar/1.0 (+lokalny monitoring wydarzen branzowych; respektuje robots.txt)"
REQUEST_TIMEOUT_S = 20
MAX_RETRIES = 2
REQUEST_DELAY_S = 2.0
DISCOVERY_KEYWORDS = [
    "webinar", "webinary", "wydarzen", "event", "konferencj", "szkolen", "meetup", "spotkani",
]
MAX_DISCOVERED_LINKS = 3
