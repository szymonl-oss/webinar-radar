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
# Cykliczne szukanie: co tydzień (domyślnie) albo codziennie — zmienisz w dashboardzie (⚙️ Ustawienia).
FREQ_WEEKLY = "co tydzień"
FREQ_DAILY = "codziennie"
FREQUENCIES = [FREQ_WEEKLY, FREQ_DAILY]
RUN_WEEKDAY = 0  # 0 = poniedziałek … 6 = niedziela
WEEKDAY_NAMES = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]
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
        # Crossweb odrzuca automatycznych klientów (HTTP 403) — domyślnie wyłączony; jego wydarzenia
        # i tak trafiają do radaru przez wyszukiwarkę internetową, jeśli strony wydarzeń są dostępne.
        "nazwa": "Crossweb",
        "search_url": "https://crossweb.pl/wydarzenia/",
        "content_selector": "main",
        "link_selector": "a[href*='/event/']",
        "aktywny": False,
    },
    {
        "nazwa": "Eventbrite",
        "search_url": "https://www.eventbrite.pl/d/poland/{query}--events/",
        "content_selector": "main",
        "link_selector": "a[href*='/e/']",
        "aktywny": True,
    },
    {
        # robots.txt Meetupu zabrania automatom wyszukiwarki (/find/) — domyślnie wyłączony.
        # Strony pojedynczych wydarzeń Meetup są dozwolone i przychodzą z wyszukiwarki internetowej.
        "nazwa": "Meetup",
        "search_url": "https://www.meetup.com/find/?keywords={query}&location=pl--Warszawa&source=EVENTS",
        "content_selector": "main",
        "link_selector": "a[href*='/events/']",
        "aktywny": False,
    },
]
# Agregatory wyłączane jednorazowo w istniejących bazach (blokują automaty / nie istnieją).
RETIRED_AGGREGATORS = ["Crossweb", "Meetup", "Konferencje Bankowe"]

# --- Nisze (tematyka) i profil NB -----------------------------------------------------------
# Dane startowe — potem nisze dodajesz/edytujesz w dashboardzie (tabela `niches`).
# Słowa kluczowe służą do rozpoznawania tematu (polska odmiana: dopasowanie po początku słowa).
# Nazwa niszy jest zapytaniem w agregatorach. Puste słowa kluczowe = szukaj po samej nazwie.

TOPICS = ["IT", "AI", "Cloud", "HR", "Cybersecurity", "Data"]

# Typy nisz: „temat” (IT, AI, Cloud…) sam czyni wydarzenie trafnym; „branża” (Bankowość, Ubezpieczenia…)
# to branża klientów — wydarzenie z branży jest trafne tylko, jeśli dotyczy też technologii (niszy-tematu).
NICHE_TOPIC = "temat"
NICHE_INDUSTRY = "branża"
NICHE_TYPES = [NICHE_TOPIC, NICHE_INDUSTRY]
NICHE_TYPE_LABELS = {NICHE_TOPIC: "Temat (technologia)", NICHE_INDUSTRY: "Branża klientów"}

DEFAULT_INDUSTRY_NICHES: dict[str, list[str]] = {
    "Ubezpieczenia": ["ubezpieczenia", "ubezpieczeniowy", "insurtech", "towarzystwo ubezpieczeń", "likwidacja szkód",
                      "underwriting", "reasekuracja", "Solvency", "IDD"],
    "Bankowość": ["bankowość", "bank", "banków", "bankach", "kredyty", "open banking", "digital banking",
                  "mobile banking", "PSD2", "KNF", "BLIK"],
    "Energetyka": ["energetyka", "energetyczny", "energia", "OZE", "fotowoltaika", "smart grid", "magazyny energii",
                   "elektrownia", "ciepłownictwo", "dystrybucja energii", "URE"],
}

DEFAULT_NICHE_KEYWORDS: dict[str, list[str]] = {
    "IT": ["software", "oprogramowanie", "programowanie", "devops", "transformacja cyfrowa", "cyfryzacja",
           "informatyka", "erp"],
    "AI": ["ai", "sztuczna inteligencja", "machine learning", "uczenie maszynowe", "llm", "genai",
           "generatywna", "copilot", "chatgpt"],
    "Cloud": ["cloud", "chmura", "chmurowy", "azure", "aws", "gcp", "google cloud", "kubernetes", "saas", "finops"],
    "HR": ["hr", "rekrutacja", "kadry", "employer branding", "talent", "zasoby ludzkie"],
    "Cybersecurity": ["cyberbezpieczeństwo", "cybersecurity", "bezpieczeństwo", "security", "ransomware",
                      "nis2", "dora", "soc"],
    "Data": ["analityka danych", "analytics", "big data", "data science", "data engineering", "power bi",
             "hurtownia danych", "danych", "bi"],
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

# Zakres przebiegu: tylko pełny przebieg liczy się jako „cykliczny” dla --if-needed.
SCOPE_FULL = "pełny"
SCOPE_COMPANY = "firma"
SCOPE_NICHE = "nisza"

# Pola, których zmiana trafia do event_changes („data” i „godzina” liczone z data_start w Warsaw).
TRACKED_FIELDS = ["data", "godzina", "prowadzacy", "link_zapisy"]
FIELD_LABELS = {"data": "Data", "godzina": "Godzina", "prowadzacy": "Prowadzący", "link_zapisy": "Link do zapisów"}

# --- Ustawienia w bazie (klucze tabeli `settings`) -----------------------------------------

LEGACY_SETTING_TOPICS = "branze"  # dawna lista branż — migrowana do tabeli `niches`
SETTING_MONTHLY_TARGET = "monthly_target"
SETTING_MIN_NB = "min_ocena_nb"
SETTING_AGGREGATORS = "aktywne_agregatory"
SETTING_NOTIFICATIONS = "powiadomienia"
SETTING_FREQUENCY = "czestotliwosc"
SETTING_RUN_WEEKDAY = "dzien_tygodnia"
SETTING_SEARCH_COMPANIES = "szukaj_firm_w_agregatorach"
SETTING_WEB_SEARCH = "szukaj_w_internecie"
SETTING_LINKEDIN_SEARCH = "szukaj_na_linkedin"
SETTING_ONLY_WEBINARS = "tylko_webinary"

DEFAULT_SETTINGS = {
    SETTING_MONTHLY_TARGET: MONTHLY_TARGET,
    SETTING_MIN_NB: 0,
    SETTING_AGGREGATORS: [a["nazwa"] for a in AGGREGATORS if a.get("aktywny", True)],
    SETTING_NOTIFICATIONS: False,
    SETTING_FREQUENCY: FREQ_WEEKLY,
    SETTING_RUN_WEEKDAY: RUN_WEEKDAY,
    SETTING_SEARCH_COMPANIES: True,
    SETTING_WEB_SEARCH: True,
    SETTING_LINKEDIN_SEARCH: True,
    SETTING_ONLY_WEBINARS: True,
}

# Format wydarzenia (ustawiany przez model). Przy „Tylko webinary” zapisujemy wyłącznie FORMAT_WEBINAR.
FORMAT_WEBINAR = "webinar"
EVENT_FORMATS = [FORMAT_WEBINAR, "konferencja", "warsztat", "meetup", "szkolenie", "inne"]

# --- Modele i limity kosztów ---------------------------------------------------------------

MODEL_EXTRACT = "claude-haiku-5-5"
MODEL_SCORE = "claude-sonnet-5-5"
EFFORT_EXTRACT = "low"
EFFORT_SCORE = "low"
MAX_TOKENS_EXTRACT = 8000
MAX_TOKENS_SCORE = 8000
# Szukanie podstrony wydarzeń firmy (jednorazowo przy dodawaniu firmy): Claude + wyszukiwarka internetowa.
MODEL_FINDER = "claude-sonnet-5-5"
EFFORT_FINDER = "low"
MAX_TOKENS_FINDER = 16000  # z zapasem na myślenie modelu i kilka wyszukiwań
FINDER_MAX_SEARCHES = 3
# Szukanie webinarów w całym internecie (na każdą aktywną niszę w przebiegu): wyszukiwarka Claude zwraca gotowe
# wydarzenia (także z publicznych LinkedIn/Facebook Events, Meetup, Eventbrite). Koszt ok. $0.05–0.15 na niszę.
WEB_SEARCH_MAX_SEARCHES = 4
WEB_SEARCH_MAX_EVENTS_PER_NICHE = 10
WEB_SEARCH_MAX_EVENTS_PER_RUN = 120
LINKEDIN_MAX_SEARCHES = 2  # osobne zapytania tylko w linkedin.com (LinkedIn Events / LinkedIn Live)
WEB_SEARCH_HORIZON_DAYS = 60
MAX_API_CALLS_PER_RUN = 150
SCORE_BATCH_SIZE = 10

# Pojedyncze zapytanie < 100 tys. tokenów. Liczymy ostrożnie ~3 znaki/token (polski tekst),
# więc 60 tys. znaków ≈ 20–30 tys. tokenów + prompt. Dłuższe strony są dzielone na fragmenty.
MAX_CHARS_PER_CHUNK = 60_000
MAX_CHUNKS_PER_PAGE = 3

# --- Scraper ---------------------------------------------------------------------------------

USER_AGENT = "WebinarRadar/1.0"
# Nazwa bota dopasowywana do grup „User-agent:” w robots.txt (tylko token produktu, nie cały nagłówek —
# inaczej słowa z opisu mogłyby przypadkiem pasować do reguł innych botów).
ROBOTS_AGENT_TOKEN = "WebinarRadar"

REQUEST_TIMEOUT_S = 20
MAX_RETRIES = 2
REQUEST_DELAY_S = 2.0
DISCOVERY_KEYWORDS = [
    "webinar", "webinary", "wydarzen", "event", "konferencj", "szkolen", "meetup", "spotkani",
]
MAX_DISCOVERED_LINKS = 3
