"""Lokalizácia (SK predvolene, CZ, EN).

Zdrojové texty sú slovenské. Šablóny sa po vykreslení prechádzajú: celé textové uzly a atribúty
(placeholder, title, aria-label) sa nahradia prekladom z tabuliek nižšie, dynamické vety riešia vzory (PATTERNS).
E-maily a hlásenia používajú rovnakú funkciu `tr(text, lang)`.
"""
from __future__ import annotations

import html as _html
import re

LANGS = {"sk": "Slovenčina", "cs": "Čeština", "en": "English"}
DEFAULT_LANG = "sk"

# slovenský text: (česky, anglicky)
T: dict[str, tuple[str, str]] = {
    "Jazyk používateľa": ("Jazyk uživatele", "User language"),
    "Podľa servera": ("Podle serveru", "Server default"),
    "O aplikácii": ("O aplikaci", "About"),
    "› O aplikácii": ("› O aplikaci", "› About"),
    "Autor": ("Autor", "Author"),
    "Použité technológie": ("Použité technologie", "Technologies used"),
    "QR kód: Buy me a coffee – Via.Imagia.com": ("QR kód: Buy me a coffee – Via.Imagia.com", "QR code: Buy me a coffee – Via.Imagia.com"),
    "Stránka O aplikácii": ("Stránka O aplikaci", "About page"),
    "Text odkazu": ("Text odkazu", "Link text"),
    "Adresa odkazu (https://…)": ("Adresa odkazu (https://…)", "Link address (https://…)"),
    "Odstrániť nahratý QR kód": ("Odstranit nahraný QR kód", "Remove uploaded QR code"),
    "Uloží sa v dátach servera, nie v inštalačnom balíku.": ("Uloží se v datech serveru, nikoli v instalačním balíčku.", "Stored in the server data, not in the installer package."),
    "Stránka O aplikácii bola uložená.": ("Stránka O aplikaci byla uložena.", "About page saved."),
    "Odkaz musí začínať https:// alebo http://.": ("Odkaz musí začínat https:// nebo http://.", "The link must start with https:// or http://."),
    "QR kód musí byť obrázok PNG, JPG, GIF alebo WebP do 500 kB.": ("QR kód musí být obrázek PNG, JPG, GIF nebo WebP do 500 kB.", "The QR code must be a PNG, JPG, GIF or WebP image up to 500 kB."),
    "PODPORA": ("PODPORA", "SUPPORT"),
    "ePACS – podpora": ("ePACS – podpora", "ePACS – support"),
    "› ePACS – podpora": ("› ePACS – podpora", "› ePACS – support"),
    "Informácie o podpore": ("Informace o podpoře", "Support information"),
    "Technické konzultace": ("Technické konzultace", "Technical consultation"),
    "Centrální Helpdesk": ("Centrální Helpdesk", "Central Helpdesk"),
    "Web projektu ePACS": ("Web projektu ePACS", "ePACS project website"),
    "Zoznam účastníkov": ("Seznam účastníků", "List of participants"),
    "Stránky ePACS vyžadujú prihlásenie na portáli ePACS; ak nie ste prihlásený, portál zobrazí prihlasovaciu stránku.":
        ("Stránky ePACS vyžadují přihlášení na portálu ePACS; pokud nejste přihlášen, portál zobrazí přihlašovací stránku.",
         "The ePACS pages require sign-in on the ePACS portal; if you are not signed in, the portal shows its login page."),
    # --- základ, prihlásenie, chyby ---
    "Odhlásiť": ("Odhlásit", "Log out"),
    "Prehľad": ("Přehled", "Overview"),
    "ROUTERY": ("ROUTERY", "ROUTERS"),
    "SPRÁVA": ("SPRÁVA", "ADMINISTRATION"),
    "Používatelia a roly": ("Uživatelé a role", "Users and roles"),
    "Routery, e-mail, server, API": ("Routery, e-mail, server, API", "Routers, e-mail, server, API"),
    "Späť na prehľad": ("Zpět na přehled", "Back to overview"),
    "Prihlásenie": ("Přihlášení", "Sign in"),
    "ePACS Monitor – prehľad prenosov a Forward Cache": ("ePACS Monitor – přehled přenosů a Forward Cache", "ePACS Monitor – transfers and Forward Cache overview"),
    "Používateľ": ("Uživatel", "User"),
    "Heslo": ("Heslo", "Password"),
    "Prihlásiť": ("Přihlásit", "Sign in"),
    "Moduly": ("Moduly", "Modules"),
    "Jazyk": ("Jazyk", "Language"),
    # --- prehľad ---
    "Prehľad prenosov všetkých routerov": ("Přehled přenosů všech routerů", "Transfers across all routers"),
    "Prijaté štúdie": ("Přijaté studie", "Received studies"),
    "Odoslané štúdie": ("Odeslané studie", "Sent studies"),
    "Prenesený objem": ("Přenesený objem", "Transferred volume"),
    "Zaseknuté zásielky": ("Zaseknuté zásilky", "Stuck deliveries"),
    "vyžaduje pozornosť": ("vyžaduje pozornost", "needs attention"),
    "bez problémov": ("bez problémů", "no problems"),
    "Prijaté a odoslané štúdie": ("Přijaté a odeslané studie", "Received and sent studies"),
    "Prijaté": ("Přijaté", "Received"),
    "Odoslané": ("Odeslané", "Sent"),
    "Upozornenia": ("Upozornění", "Alerts"),
    "Otvoriť Forward cache": ("Otevřít Forward cache", "Open Forward cache"),
    "Všetko v poriadku.": ("Vše v pořádku.", "All good."),
    "Žiadne zaseknuté zásielky.": ("Žádné zaseknuté zásilky.", "No stuck deliveries."),
    "Routery (AET)": ("Routery (AET)", "Routers (AET)"),
    "Kliknutím otvoríš detail s prenosmi": ("Kliknutím otevřeš detail s přenosy", "Click to open the transfer detail"),
    "V poriadku": ("V pořádku", "OK"),
    "Problém": ("Problém", "Problem"),
    "Objem": ("Objem", "Volume"),
    "Čakajúce ciele:": ("Čekající cíle:", "Waiting destinations:"),
    ", zaseknuté:": (", zaseknuté:", ", stuck:"),
    "Detail routera": ("Detail routeru", "Router detail"),
    "Zatiaľ nie je pridaný žiadny router.": ("Zatím není přidán žádný router.", "No router has been added yet."),
    "Pridať router": ("Přidat router", "Add router"),
    "Najaktívnejšie pracoviská": ("Nejaktivnější pracoviště", "Most active sites"),
    "Žiadne údaje za obdobie.": ("Žádná data za období.", "No data for this period."),
    "Podľa modality": ("Podle modality", "By modality"),
    "Žiadne údaje.": ("Žádná data.", "No data."),
    "Obdobie": ("Období", "Period"),
    "Dnes": ("Dnes", "Today"),
    "7 dní": ("7 dní", "7 days"),
    "30 dní": ("30 dní", "30 days"),
    "Rok": ("Rok", "Year"),
    "Po": ("Po", "Mo"), "Ut": ("Út", "Tu"), "St": ("St", "We"), "Št": ("Čt", "Th"), "Pi": ("Pá", "Fr"), "So": ("So", "Sa"), "Ne": ("Ne", "Su"),
    # --- detail routera ---
    "Routery": ("Routery", "Routers"),
    "› Správa": ("› Správa", "› Administration"),
    "Prehľad": ("Přehled", "Overview"),
    "Vaša rola nezobrazuje mená pacientov.": ("Vaše role nezobrazuje jména pacientů.", "Your role does not show patient names."),
    "Zobrazujú sa len pracoviská, ktoré vám pridelil admin.": ("Zobrazují se jen pracoviště, která vám přidělil admin.", "Only the sites assigned to you by the admin are shown."),
    "Čakajúce ciele": ("Čekající cíle", "Waiting destinations"),
    "Podľa pracovísk": ("Podle pracovišť", "By site"),
    "Logy": ("Logy", "Logs"),
    "Hľadať": ("Hledat", "Search"),
    "Zrušiť": ("Zrušit", "Cancel"),
    "‹ Späť": ("‹ Zpět", "‹ Back"),
    "Ďalej ›": ("Dále ›", "Next ›"),
    "Čas": ("Čas", "Time"),
    "Odosielateľ": ("Odesílatel", "Sender"),
    "Príjemca": ("Příjemce", "Recipient"),
    "Pacient": ("Pacient", "Patient"),
    "Modalita": ("Modalita", "Modality"),
    "Popis": ("Popis", "Description"),
    "Série": ("Série", "Series"),
    "Obrázky": ("Obrázky", "Images"),
    "Veľkosť": ("Velikost", "Size"),
    "Trvanie": ("Trvání", "Duration"),
    "Stav": ("Stav", "Status"),
    "skryté": ("skryté", "hidden"),
    "Hotovo": ("Hotovo", "Done"),
    "Prebieha": ("Probíhá", "In progress"),
    "Žiadne prenosy v zvolenom období.": ("Žádné přenosy ve zvoleném období.", "No transfers in the selected period."),
    "Prijaté od": ("Přijaté od", "Received from"),
    "Odoslané na": ("Odeslané na", "Sent to"),
    "Podiel": ("Podíl", "Share"),
    "Štúdií": ("Studií", "Studies"),
    "Obrázkov": ("Obrázků", "Images"),
    "Posledný prenos": ("Poslední přenos", "Last transfer"),
    "Žiadne prenosy.": ("Žádné přenosy.", "No transfers."),
    "Aplikácia údaje len číta. Nič nemaže ani neposiela znova; zásah robí správca priamo na routeri.":
        ("Aplikace data pouze čte. Nic nemaže ani neodesílá znovu; zásah provádí správce přímo na routeru.",
         "The application only reads data. It deletes nothing and resends nothing; intervention is done by the administrator on the router."),
    "Cieľ": ("Cíl", "Destination"),
    "Názov": ("Název", "Name"),
    "Čaká od": ("Čeká od", "Waiting since"),
    "Vek": ("Stáří", "Age"),
    "Pokusov": ("Pokusů", "Attempts"),
    "Dôvod (z logu)": ("Důvod (z logu)", "Reason (from log)"),
    "Forward cache je prázdna.": ("Forward cache je prázdná.", "Forward cache is empty."),
    "Úroveň": ("Úroveň", "Level"),
    "Zdroj": ("Zdroj", "Source"),
    "Správa": ("Zpráva", "Message"),
    "Žiadne chybové udalosti.": ("Žádné chybové události.", "No error events."),
    "Hľadať pacienta, pracovisko, popis alebo UID…": ("Hledat pacienta, pracoviště, popis nebo UID…", "Search patient, site, description or UID…"),
    "Hľadať pracovisko, popis alebo UID…": ("Hledat pracoviště, popis nebo UID…", "Search site, description or UID…"),
    "Smer": ("Směr", "Direction"),
    "AE title cieľa nerozpoznaný": ("AE title cíle nerozpoznán", "Destination AE title not recognised"),
    "AE title odosielateľa nerozpoznaný": ("AE title odesílatele nerozpoznán", "Sender AE title not recognised"),
    "odmietnuté bez udania dôvodu": ("odmítnuto bez udání důvodu", "rejected without a reason"),
    # --- nastavenia ---
    "Routery, e-mail, server a API": ("Routery, e-mail, server a API", "Routers, e-mail, server and API"),
    "E-mail (SMTP SSL)": ("E-mail (SMTP SSL)", "E-mail (SMTP SSL)"),
    "Server a certifikát": ("Server a certifikát", "Server and certificate"),
    "API a RSS": ("API a RSS", "API and RSS"),
    "Routery (ePACS instancie)": ("Routery (ePACS instance)", "Routers (ePACS instances)"),
    "Adresa": ("Adresa", "Address"),
    "Posledný zber": ("Poslední sběr", "Last collection"),
    "Vypnutý": ("Vypnutý", "Disabled"),
    "Chyba": ("Chyba", "Error"),
    "Čaká na zber": ("Čeká na sběr", "Waiting for collection"),
    "Adresa webu routera": ("Adresa webu routeru", "Router web address"),
    "Login (len na čítanie)": ("Login (jen ke čtení)", "Login (read-only)"),
    "Login (účet len na čítanie)": ("Login (účet jen ke čtení)", "Login (read-only account)"),
    "Nové heslo (prázdne = bez zmeny)": ("Nové heslo (prázdné = beze změny)", "New password (empty = unchanged)"),
    "Interval zberu (min)": ("Interval sběru (min)", "Collection interval (min)"),
    "Zaseknutie po (hodinách)": ("Zaseknutí po (hodinách)", "Stuck after (hours)"),
    "Zber zapnutý": ("Sběr zapnut", "Collection enabled"),
    "Uložiť": ("Uložit", "Save"),
    "Diagnostika posledného zberu (bez údajov o pacientoch)": ("Diagnostika posledního sběru (bez údajů o pacientech)", "Last collection diagnostics (no patient data)"),
    "Otestovať pripojenie": ("Otestovat připojení", "Test connection"),
    "Spustiť zber teraz": ("Spustit sběr nyní", "Run collection now"),
    "Odstrániť": ("Odstranit", "Delete"),
    "E-mailové notifikácie (SMTP, SSL)": ("E-mailové notifikace (SMTP, SSL)", "E-mail notifications (SMTP, SSL)"),
    "SMTP server": ("SMTP server", "SMTP server"),
    "Zabezpečenie": ("Zabezpečení", "Security"),
    "SSL/TLS (implicitné, port 465)": ("SSL/TLS (implicitní, port 465)", "SSL/TLS (implicit, port 465)"),
    "STARTTLS (port 587)": ("STARTTLS (port 587)", "STARTTLS (port 587)"),
    "Odosielateľ (From)": ("Odesílatel (From)", "Sender (From)"),
    "Príjemcovia (oddelené čiarkou)": ("Příjemci (oddělené čárkou)", "Recipients (comma separated)"),
    "SÚHRN": ("SOUHRN", "SUMMARY"),
    "Denný súhrn o": ("Denní souhrn v", "Daily summary at"),
    "Týždenný súhrn,": ("Týdenní souhrn,", "Weekly summary,"),
    "o": ("v", "at"),
    "Mesačný súhrn, 1. v mesiaci": ("Měsíční souhrn, 1. v měsíci", "Monthly summary, on the 1st of the month"),
    "OKAMŽITÉ UPOZORNENIA": ("OKAMŽITÁ UPOZORNĚNÍ", "INSTANT ALERTS"),
    "Zásielka čaká dlhšie ako limit routera": ("Zásilka čeká déle než limit routeru", "Delivery waits longer than the router limit"),
    "Router alebo prihlásenie nedostupné": ("Router nebo přihlášení nedostupné", "Router or login unavailable"),
    "Opakovať každých": ("Opakovat každých", "Repeat every"),
    "hodín": ("hodin", "hours"),
    "E-maily neobsahujú mená pacientov.": ("E-maily neobsahují jména pacientů.", "E-mails do not contain patient names."),
    "OVERENIE CERTIFIKÁTU POŠTOVÉHO SERVERA": ("OVĚŘENÍ CERTIFIKÁTU POŠTOVNÍHO SERVERU", "MAIL SERVER CERTIFICATE VERIFICATION"),
    "Dôveryhodnosť": ("Důvěryhodnost", "Trust"),
    "Systémové CA (štandardné)": ("Systémové CA (standardní)", "System CAs (default)"),
    "Vlastná (interná) CA, nahrajte nižšie": ("Vlastní (interní) CA, nahrajte níže", "Custom (internal) CA, upload below"),
    "Neoverovať (nezabezpečené, len ako núdzové riešenie)": ("Neověřovat (nezabezpečené, jen jako nouzové řešení)", "Do not verify (insecure, emergency use only)"),
    "Overovať, že meno v certifikáte sedí s menom SMTP servera": ("Ověřovat, že jméno v certifikátu odpovídá jménu SMTP serveru", "Verify that the certificate name matches the SMTP server name"),
    "Povoliť staršie certifikáty a staršie TLS (SHA-1, krátke kľúče, TLS 1.0/1.1)": ("Povolit starší certifikáty a starší TLS (SHA-1, krátké klíče, TLS 1.0/1.1)", "Allow older certificates and older TLS (SHA-1, short keys, TLS 1.0/1.1)"),
    "Uložiť nastavenia": ("Uložit nastavení", "Save settings"),
    "VLASTNÁ CA": ("VLASTNÍ CA", "CUSTOM CA"),
    "Nahrať CA certifikát": ("Nahrát CA certifikát", "Upload CA certificate"),
    "Nahrajte koreňový (príp. aj sprostredkujúci) certifikát internej CA, nie certifikát poštového servera.":
        ("Nahrajte kořenový (příp. i zprostředkující) certifikát interní CA, nikoli certifikát poštovního serveru.",
         "Upload the root (and optionally intermediate) certificate of the internal CA, not the mail server certificate."),
    "Odoslať testovací e-mail": ("Odeslat testovací e-mail", "Send test e-mail"),
    "Server": ("Server", "Server"),
    "Adresa počúvania": ("Adresa naslouchání", "Listen address"),
    "Port (HTTPS)": ("Port (HTTPS)", "Port (HTTPS)"),
    "Názov servera (hostname)": ("Název serveru (hostname)", "Server name (hostname)"),
    "Reštartovať službu": ("Restartovat službu", "Restart service"),
    "HTTPS certifikát": ("HTTPS certifikát", "HTTPS certificate"),
    "Vlastnoručne podpísaný": ("Self-signed", "Self-signed"),
    "Vlastný certifikát": ("Vlastní certifikát", "Own certificate"),
    "Odtlačok SHA-256:": ("Otisk SHA-256:", "SHA-256 fingerprint:"),
    "Certifikát (.pfx/.p12 alebo .crt/.pem, môže obsahovať reťaz)": ("Certifikát (.pfx/.p12 nebo .crt/.pem, může obsahovat řetězec)", "Certificate (.pfx/.p12 or .crt/.pem, may include the chain)"),
    "Súkromný kľúč (.key/.pem, ak nie je v .pfx)": ("Soukromý klíč (.key/.pem, pokud není v .pfx)", "Private key (.key/.pem, if not in .pfx)"),
    "Heslo k .pfx alebo kľúču": ("Heslo k .pfx nebo klíči", "Password for the .pfx or key"),
    "Pred zapnutím sa overí platnosť a či kľúč patrí k certifikátu. Pôvodný certifikát sa zálohuje. Po nahraní sa služba automaticky reštartuje.":
        ("Před zapnutím se ověří platnost a zda klíč patří k certifikátu. Původní certifikát se zálohuje. Po nahrání se služba automaticky restartuje.",
         "Before activation the validity and the key/certificate match are verified. The original certificate is backed up. The service restarts automatically after upload."),
    "Nahrať a použiť": ("Nahrát a použít", "Upload and use"),
    "Vrátiť vlastnoručne podpísaný": ("Vrátit self-signed", "Revert to self-signed"),
    "Nový token (zobrazí sa len raz):": ("Nový token (zobrazí se jen jednou):", "New token (shown only once):"),
    "API (JSON)": ("API (JSON)", "API (JSON)"),
    "Prístup cez hlavičku": ("Přístup přes hlavičku", "Access via header"),
    ". Token dedí oprávnenia svojej roly (marketing nikdy nedostane mená pacientov).":
        (". Token dědí oprávnění své role (marketing nikdy nedostane jména pacientů).", ". The token inherits the permissions of its role (marketing never receives patient names)."),
    "RSS": ("RSS", "RSS"),
    "Kanály pre čítačky a monitoring. Odkaz obsahuje token, neobsahujú mená pacientov.":
        ("Kanály pro čtečky a monitoring. Odkaz obsahuje token, neobsahují jména pacientů.", "Feeds for readers and monitoring. The link contains a token; no patient names are included."),
    "Úplná adresa:": ("Úplná adresa:", "Full address:"),
    ", napr.": (", např.", ", e.g."),
    "Úplná adresa má tvar": ("Úplná adresa má tvar", "The full address looks like"),
    ". Token vytvor nižšie v zozname tokenov; čítačka musí dôverovať certifikátu servera.":
        (". Token vytvoř níže v seznamu tokenů; čtečka musí důvěřovat certifikátu serveru.", ". Create a token in the token list below; the reader must trust the server certificate."),
    "Jednorazové odoslanie štatistík": ("Jednorázové odeslání statistik", "One-off statistics e-mail"),
    "Posledných 24 hodín": ("Posledních 24 hodin", "Last 24 hours"),
    "Posledných 7 dní": ("Posledních 7 dní", "Last 7 days"),
    "Posledných 30 dní": ("Posledních 30 dní", "Last 30 days"),
    "Príjemca (prázdne = nastavení príjemcovia)": ("Příjemce (prázdné = nastavení příjemci)", "Recipient (empty = configured recipients)"),
    "Odoslať štatistiky": ("Odeslat statistiky", "Send statistics"),
    "Štatistiky boli odoslané.": ("Statistiky byly odeslány.", "Statistics sent."),
    "Neplatná e-mailová adresa príjemcu.": ("Neplatná e-mailová adresa příjemce.", "Invalid recipient e-mail address."),
    "Export štatistík (CSV)": ("Export statistik (CSV)", "Statistics export (CSV)"),
    "Od dňa": ("Od dne", "From date"),
    "Do dňa": ("Do dne", "To date"),
    "Prijaté aj odoslané": ("Přijaté i odeslané", "Received and sent"),
    "Všetky": ("Všechny", "All"),
    "Rozdeliť podľa:": ("Rozdělit podle:", "Split by:"),
    "Dní": ("Dnů", "Days"),
    "Organizácií": ("Organizací", "Organizations"),
    "Modalít": ("Modalit", "Modalities"),
    "Ak zadáte dátumy, obdobie sa ignoruje. Export neobsahuje údaje o pacientoch. Pri rozdelení podľa modalít sa štúdia s viacerými modalitami započíta do každej z nich.":
        ("Pokud zadáte data, období se ignoruje. Export neobsahuje údaje o pacientech. Při rozdělení podle modalit se studie s více modalitami započítá do každé z nich.",
         "If you enter dates, the period is ignored. The export contains no patient data. When split by modality, a study with several modalities is counted in each of them."),
    "Stiahnuť CSV": ("Stáhnout CSV", "Download CSV"),
    "API, RSS a export štatistík": ("API, RSS a export statistik", "API, RSS and statistics export"),
    "Neplatné obdobie.": ("Neplatné období.", "Invalid period."),
    "Osobné e-maily": ("Osobní e-maily", "Personal e-mails"),
    "(na e-mail používateľa; len údaje za jeho pridelené ePACS routery a pracoviská, bez mien pacientov)":
        ("(na e-mail uživatele; pouze údaje za jeho přidělené ePACS routery a pracoviště, bez jmen pacientů)", "(to the user's e-mail; only data for their assigned ePACS routers and sites, no patient names)"),
    "Denný súhrn": ("Denní souhrn", "Daily summary"),
    "Týždenný súhrn": ("Týdenní souhrn", "Weekly summary"),
    "Mesačný súhrn": ("Měsíční souhrn", "Monthly summary"),
    "Okamžité upozornenia na zaseknuté zásielky": ("Okamžitá upozornění na zaseknuté zásilky", "Instant alerts for stuck deliveries"),
    "Osobné e-maily sa nezapli: používateľ nemá vyplnený e-mail.": ("Osobní e-maily se nezapnuly: uživatel nemá vyplněný e-mail.", "Personal e-mails were not enabled: the user has no e-mail address."),
    " Zobrazená chyba zberu je z posledného zberu a zmizne až po úspešnom zbere – spusti „Spustiť zber teraz“.":
        (" Zobrazená chyba sběru je z posledního sběru a zmizí až po úspěšném sběru – spusť „Spustit sběr nyní“.", " The collection error shown is from the last collection and disappears only after a successful one – run “Run collection now”."),
    "Tokeny": ("Tokeny", "Tokens"),
    "Rola": ("Role", "Role"),
    "Vytvorený": ("Vytvořen", "Created"),
    "Naposledy použitý": ("Naposledy použit", "Last used"),
    "Zrušený": ("Zrušen", "Revoked"),
    "Zatiaľ žiadne tokeny.": ("Zatím žádné tokeny.", "No tokens yet."),
    "Vytvoriť token": ("Vytvořit token", "Create token"),
    "napr. router-d": ("např. router-d", "e.g. router-d"),
    # --- používatelia ---
    "Používatelia": ("Uživatelé", "Users"),
    "Prehľad ": ("Přehled ", "Overview "),
    "Meno": ("Jméno", "Name"),
    "Prístup k": ("Přístup k", "Access to"),
    "Posledné prihlásenie": ("Poslední přihlášení", "Last sign-in"),
    "nič nepridelené – nevidí žiadny router": ("nic nepřiděleno – nevidí žádný router", "nothing assigned – sees no router"),
    "podľa roly": ("podle role", "by role"),
    "Aktívny": ("Aktivní", "Active"),
    "Pozastavený": ("Pozastavený", "Suspended"),
    "Zobrazované meno": ("Zobrazované jméno", "Display name"),
    "E-mail": ("E-mail", "E-mail"),
    "Nové heslo (min. 12 znakov, prázdne = bez zmeny)": ("Nové heslo (min. 12 znaků, prázdné = beze změny)", "New password (min. 12 characters, empty = unchanged)"),
    "Aktívny účet": ("Aktivní účet", "Active account"),
    "Pridelené routery a pracoviská": ("Přidělené routery a pracoviště", "Assigned routers and sites"),
    "(pracoviská oddeľ čiarkou, prázdne = všetky pracoviská routera; uplatní sa len pre roly s obmedzením na pridelené pracoviská)":
        ("(pracoviště odděl čárkou, prázdné = všechna pracoviště routeru; uplatní se jen pro role omezené na přidělená pracoviště)",
         "(separate sites with commas, empty = all sites of the router; applies only to roles limited to assigned sites)"),
    "Pridať používateľa": ("Přidat uživatele", "Add user"),
    "Prihlasovacie meno": ("Přihlašovací jméno", "Username"),
    "Heslo (min. 12 znakov)": ("Heslo (min. 12 znaků)", "Password (min. 12 characters)"),
    "Pridelené routery": ("Přidělené routery", "Assigned routers"),
    "(platí pre roly obmedzené na pridelené pracoviská, napr. recepcia a lekár; pracoviská oddeľ čiarkou, prázdne = všetky pracoviská routera)":
        ("(platí pro role omezené na přidělená pracoviště, např. recepce a lékař; pracoviště odděl čárkou, prázdné = všechna pracoviště routeru)",
         "(applies to roles limited to assigned sites, e.g. reception and physician; separate sites with commas, empty = all sites of the router)"),
    "Najprv pridaj router v Nastaveniach.": ("Nejprve přidej router v Nastavení.", "Add a router in Settings first."),
    "Vytvoriť": ("Vytvořit", "Create"),
    "Oprávnenia podľa roly": ("Oprávnění podle role", "Permissions by role"),
    "— zaškrtni, čo má rola vidieť; admin má vždy všetko": ("— zaškrtni, co má role vidět; admin má vždy vše", "— tick what the role may see; admin always has everything"),
    "Oprávnenie": ("Oprávnění", "Permission"),
    "Vidí len pridelené pracoviská": ("Vidí jen přidělená pracoviště", "Sees only assigned sites"),
    "Rola vidí iba routery a pracoviská pridelené v zozname používateľov.": ("Role vidí pouze routery a pracoviště přidělená v seznamu uživatelů.", "The role sees only the routers and sites assigned in the user list."),
    "Uložiť oprávnenia": ("Uložit oprávnění", "Save permissions"),
    "Obnoviť predvolené": ("Obnovit výchozí", "Restore defaults"),
    "napr. site-1.example, site-2.example": ("např. site-1.example, site-2.example", "e.g. site-1.example, site-2.example"),
    "pracoviská (voliteľné)": ("pracoviště (volitelné)", "sites (optional)"),
    "Prehľad štatistík": ("Přehled statistik", "Statistics overview"),
    "Detail routera a zoznam prenosov": ("Detail routeru a seznam přenosů", "Router detail and transfer list"),
    "Mená pacientov": ("Jména pacientů", "Patient names"),
    "Objemy dát": ("Objemy dat", "Data volumes"),
    "Forward cache": ("Forward cache", "Forward cache"),
    "Logy routera": ("Logy routeru", "Router logs"),
    "E-mailové upozornenia": ("E-mailová upozornění", "E-mail alerts"),
    "API a RSS ": ("API a RSS ", "API and RSS "),
    "Správa (používatelia, nastavenia)": ("Správa (uživatelé, nastavení)", "Administration (users, settings)"),
    "Rola": ("Role", "Role"),
    # roly
    "Laborant": ("Laborant", "Lab technician"), "Lekár": ("Lékař", "Physician"), "Ekonóm": ("Ekonom", "Accountant"), "Recepcia": ("Recepce", "Reception"),
    "Marketing": ("Marketing", "Marketing"),
    # --- hlásenia ---
    "Oprávnenia rolí boli vrátené na predvolené.": ("Oprávnění rolí byla vrácena na výchozí.", "Role permissions were restored to defaults."),
    "Oprávnenia rolí boli uložené.": ("Oprávnění rolí byla uložena.", "Role permissions were saved."),
    "Vyplň meno a vyber platnú rolu.": ("Vyplň jméno a vyber platnou roli.", "Enter a username and choose a valid role."),
    "Používateľ s týmto menom už existuje.": ("Uživatel s tímto jménem již existuje.", "A user with this name already exists."),
    "Používateľ bol vytvorený.": ("Uživatel byl vytvořen.", "User created."),
    "Neplatná rola.": ("Neplatná role.", "Invalid role."),
    "Nemôžeš si odobrať vlastný prístup ani rolu admin.": ("Nemůžeš si odebrat vlastní přístup ani roli admin.", "You cannot remove your own access or the admin role."),
    "Zmeny boli uložené.": ("Změny byly uloženy.", "Changes saved."),
    "Vyplň AET a adresu webu routera (http:// alebo https://).": ("Vyplň AET a adresu webu routeru (http:// nebo https://).", "Enter the AET and the router web address (http:// or https://)."),
    "Router s týmto AET už existuje.": ("Router s tímto AET již existuje.", "A router with this AET already exists."),
    "Router bol uložený.": ("Router byl uložen.", "Router saved."),
    "Router bol odstránený aj s jeho údajmi.": ("Router byl odstraněn i s jeho daty.", "Router deleted together with its data."),
    "E-mailové nastavenia boli uložené.": ("E-mailová nastavení byla uložena.", "E-mail settings saved."),
    "Testovací e-mail bol odoslaný.": ("Testovací e-mail byl odeslán.", "Test e-mail sent."),
    "Neplatný port.": ("Neplatný port.", "Invalid port."),
    "Služba sa reštartuje, obnov stránku o niekoľko sekúnd.": ("Služba se restartuje, obnov stránku za několik sekund.", "The service is restarting, reload the page in a few seconds."),
    "Certifikát bol nainštalovaný. Služba sa reštartuje, obnov stránku.": ("Certifikát byl nainstalován. Služba se restartuje, obnov stránku.", "Certificate installed. The service is restarting, reload the page."),
    "Vrátený vlastnoručne podpísaný certifikát. Služba sa reštartuje.": ("Vrácen self-signed certifikát. Služba se restartuje.", "Self-signed certificate restored. The service is restarting."),
    "Neplatná rola tokenu.": ("Neplatná role tokenu.", "Invalid token role."),
    "Token bol zrušený.": ("Token byl zrušen.", "Token revoked."),
    "Jazyk bol uložený.": ("Jazyk byl uložen.", "Language saved."),
    "Nesprávne meno alebo heslo.": ("Nesprávné jméno nebo heslo.", "Wrong username or password."),
    "Prihlasovacia stránka routera sa nepodarilo vyplniť.": ("Přihlašovací stránku routeru se nepodařilo vyplnit.", "Could not fill in the router login page."),
    "Prihlásenie je v poriadku": ("Přihlášení je v pořádku", "Login OK"),
    # jazykové nastavenia
    "Jazyk aplikácie a e-mailov": ("Jazyk aplikace a e-mailů", "Application and e-mail language"),
    "Predvolený jazyk aplikácie": ("Výchozí jazyk aplikace", "Default application language"),
    "Jazyk e-mailov": ("Jazyk e-mailů", "E-mail language"),
    "Každý používateľ si môže jazyk zmeniť v hornej lište (SK / CZ / EN); e-maily chodia vždy v jazyku nastavenom tu.":
        ("Každý uživatel si může jazyk změnit v horní liště (SK / CZ / EN); e-maily chodí vždy v jazyce nastaveném zde.",
         "Each user can change the language in the top bar (SK / CZ / EN); e-mails are always sent in the language set here."),
}

_RENAMED = {
    'Routery, e-mail, server, API': ('ePACS routery, e-mail, server, API', ('ePACS routery, e-mail, server, API', 'ePACS routers, e-mail, server, API')),
    'Routery, e-mail, server a API': ('ePACS routery, e-mail, server a API', ('ePACS routery, e-mail, server a API', 'ePACS routers, e-mail, server and API')),
    'Prehľad prenosov všetkých routerov': ('Prehľad prenosov všetkých ePACS routerov', ('Přehled přenosů všech ePACS routerů', 'Transfers across all ePACS routers')),
    'Routery (AET)': ('ePACS routery (AET)', ('ePACS routery (AET)', 'ePACS routers (AET)')),
    'Detail routera': ('Detail ePACS routera', ('Detail ePACS routeru', 'ePACS router detail')),
    'Pridať router': ('Pridať ePACS router', ('Přidat ePACS router', 'Add ePACS router')),
    'Routery': ('ePACS routery', ('ePACS routery', 'ePACS routers')),
    'Routery (ePACS instancie)': ('ePACS routery', ('ePACS routery', 'ePACS routers')),
    'Adresa webu routera': ('Adresa webu ePACS routera', ('Adresa webu ePACS routeru', 'ePACS router web address')),
    'Zásielka čaká dlhšie ako limit routera': ('Zásielka čaká dlhšie ako limit ePACS routera', ('Zásilka čeká déle než limit ePACS routeru', 'Delivery waits longer than the ePACS router limit')),
    'Router alebo prihlásenie nedostupné': ('ePACS router alebo prihlásenie nedostupné', ('ePACS router nebo přihlášení nedostupné', 'ePACS router or login unavailable')),
    'nič nepridelené – nevidí žiadny router': ('nič nepridelené – nevidí žiadny ePACS router', ('nic nepřiděleno – nevidí žádný ePACS router', 'nothing assigned – sees no ePACS router')),
    'Pridelené routery a pracoviská': ('Pridelené ePACS routery a pracoviská', ('Přidělené ePACS routery a pracoviště', 'Assigned ePACS routers and sites')),
    'Pridelené routery': ('Pridelené ePACS routery', ('Přidělené ePACS routery', 'Assigned ePACS routers')),
    'Najprv pridaj router v Nastaveniach.': ('Najprv pridaj ePACS router v Nastaveniach.', ('Nejprve přidej ePACS router v Nastavení.', 'Add an ePACS router in Settings first.')),
    'Rola vidí iba routery a pracoviská pridelené v zozname používateľov.': ('Rola vidí iba ePACS routery a pracoviská pridelené v zozname používateľov.', ('Role vidí pouze ePACS routery a pracoviště přidělená v seznamu uživatelů.', 'The role sees only the ePACS routers and sites assigned in the user list.')),
    'Zatiaľ nie je pridaný žiadny router.': ('Zatiaľ nie je pridaný žiadny ePACS router.', ('Zatím není přidán žádný ePACS router.', 'No ePACS router has been added yet.')),
    'Detail routera a zoznam prenosov': ('Detail ePACS routera a zoznam prenosov', ('Detail ePACS routeru a seznam přenosů', 'ePACS router detail and transfer list')),
    'Logy routera': ('Logy ePACS routera', ('Logy ePACS routeru', 'ePACS router logs')),
    'Vyplň AET a adresu webu routera (http:// alebo https://).': ('Vyplň AET a adresu webu ePACS routera (http:// alebo https://).', ('Vyplň AET a adresu webu ePACS routeru (http:// nebo https://).', 'Enter the AET and the ePACS router web address (http:// or https://).')),
    'Router s týmto AET už existuje.': ('ePACS router s týmto AET už existuje.', ('ePACS router s tímto AET již existuje.', 'An ePACS router with this AET already exists.')),
    'Router bol uložený.': ('ePACS router bol uložený.', ('ePACS router byl uložen.', 'ePACS router saved.')),
    'Router bol odstránený aj s jeho údajmi.': ('ePACS router bol odstránený aj s jeho údajmi.', ('ePACS router byl odstraněn i s jeho daty.', 'ePACS router deleted together with its data.')),
    'Router sa nenašiel.': ('ePACS router sa nenašiel.', ('ePACS router nebyl nalezen.', 'ePACS router not found.')),
    "pracoviská oddeľ čiarkou, prázdne = všetky pracoviská routera": ("pracoviská oddeľ čiarkou, prázdne = všetky pracoviská ePACS routera", ("pracoviště odděl čárkou, prázdné = všechna pracoviště ePACS routeru", "separate sites with commas, empty = all sites of the ePACS router")),
}
for _old, (_new, _tr) in _RENAMED.items():
    T.pop(_old, None)
    T[_new] = _tr
# dlhé vety s pracoviskami routera (zmena textu v šablóne)
for _k in list(T):
    if "pracoviská routera" in _k:
        _cs, _en = T.pop(_k)
        T[_k.replace("pracoviská routera", "pracoviská ePACS routera")] = (_cs.replace("pracoviště routeru", "pracoviště ePACS routeru"), _en.replace("sites of the router", "sites of the ePACS router"))

# vzory pre vety s premennými: (regex nad slovenským textom, česká šablóna, anglická šablóna)
_P = [
    (r"(.*?)(\d+) záznamov(.*)", r"\1\2 záznamů\3", r"\1\2 records\3"),
    (r"(.*?)(\d+) odosielateľov · (\d+) štúdií(.*)", r"\1\2 odesílatelů · \3 studií\4", r"\1\2 senders · \3 studies\4"),
    (r"(.*?)(\d+) príjemcov · (\d+) štúdií(.*)", r"\1\2 příjemců · \3 studií\4", r"\1\2 recipients · \3 studies\4"),
    (r"(\S+): (\d+) štúdi[aeí]+ čaká (.+)", r"\1: \2 studií čeká \3", r"\1: \2 studies waiting \3"),
    (r"bez porovnania", "bez porovnání", "no comparison"),
    (r"([+-]\d+) % oproti predchádzajúcemu obdobiu", r"\1 % oproti předchozímu období", r"\1 % vs. previous period"),
    (r"znamená všetky sieťové rozhrania, aplikácia je teda dostupná aj z iných počítačov\. Pri zmene portu uprav aj pravidlo Windows Firewall \(",
     "znamená všechna síťová rozhraní, aplikace je tedy dostupná i z jiných počítačů. Při změně portu uprav i pravidlo Windows Firewall (",
     "means all network interfaces, so the application is reachable from other computers too. When changing the port also adjust the Windows Firewall rule ("),
    
    (r"(\d+) upozornení", r"\1 upozornění", r"\1 alerts"),
    (r"(\d+) zaseknutá zásielka", r"\1 zaseknutá zásilka", r"\1 stuck delivery"),
    (r"zaseknutá zásielka", "zaseknutá zásilka", "stuck delivery"),
    (r"Problém: (\d+) upozornení", r"Problém: \1 upozornění", r"Problem: \1 alerts"),
    (r"z toho zaseknuté: (\d+)", r"z toho zaseknuté: \1", r"of which stuck: \1"),
    (r"· strana (\d+) z (\d+)", r"· strana \1 z \2", r"· page \1 of \2"),
    (r"pre „(.*)“ \(celá uložená história\)", r"pro „\1“ (celá uložená historie)", r"for “\1” (entire stored history)"),
    (r"Prijaté \((.+)\)", r"Přijaté (\1)", r"Received (\1)"),
    (r"Odoslané \((.+)\)", r"Odeslané (\1)", r"Sent (\1)"),
    (r"Forward cache \((\d+)\)", r"Forward cache (\1)", r"Forward cache (\1)"),
    (r"(\d+) odosielateľov · (\d+) štúdií", r"\1 odesílatelů · \2 studií", r"\1 senders · \2 studies"),
    (r"(\d+) príjemcov · (\d+) štúdií", r"\1 příjemců · \2 studií", r"\1 recipients · \2 studies"),
    (r"(.*)· posledný zber (.*)", r"\1· poslední sběr \2", r"\1· last collection \2"),
    (r"(.*)posledný zber (.*)", r"\1poslední sběr \2", r"\1last collection \2"),
    (r"· od (.+)", r"· od \1", r"· since \1"),
    (r"Upraviť: (.+)", r"Upravit: \1", r"Edit: \1"),
    (r"Upraviť (.+)", r"Upravit \1", r"Edit \1"),
    (r"Verzia (.+?) · ©(.*)", r"Verze \1 · ©\2", r"Version \1 · ©\2"),
    (r"Chyba (\d+)", r"Chyba \1", r"Error \1"),
    (r"Heslo \(uložené, prázdne = bez zmeny\)", "Heslo (uloženo, prázdné = beze změny)", "Password (saved, empty = unchanged)"),
    (r"Posledná chyba odosielania: (.*)", r"Poslední chyba odesílání: \1", r"Last sending error: \1"),
    (r": nahraná \((.*)\)", r": nahrána (\1)", r": uploaded (\1)"),
    (r": nenahraná", ": nenahrána", ": not uploaded"),
    (r"· platí do (.+) \(zostáva (\d+) dní\)", r"· platí do \1 (zbývá \2 dní)", r"· valid until \1 (\2 days left)"),
    (r"Subjekt: (.*) · Vydavateľ: (.*)", r"Subjekt: \1 · Vydavatel: \2", r"Subject: \1 · Issuer: \2"),
    (r"Mená: (.*)", r"Jména: \1", r"Names: \1"),
    (r"Zber: (.*)", r"Sběr: \1", r"Collection: \1"),
    (r"Odoslanie zlyhalo: (.*)", r"Odeslání selhalo: \1", r"Sending failed: \1"),
    (r"(\d+) štúdií? čaká (.+)", r"\1 studií čeká \2", r"\1 studies waiting \2"),
    (r"(\d+) dní", r"\1 dní", r"\1 days"),
    (r"(\S+): (\d+) štúdií čaká (.+)", r"\1: \2 studií čeká \3", r"\1: \2 studies waiting \3"),
    (r"ePACS router (.+) je nedostupný alebo prihlásenie zlyháva: (.*)", r"ePACS router \1 je nedostupný nebo přihlášení selhává: \2", r"ePACS router \1 is unreachable or login fails: \2"),
    (r"Uložené\. Zmena sa prejaví po reštarte služby; pri novom porte uprav pravidlo firewallu \((.*)\)\.",
     r"Uloženo. Změna se projeví po restartu služby; při novém portu uprav pravidlo firewallu (\1).",
     r"Saved. The change takes effect after the service restarts; for a new port also adjust the firewall rule (\1)."),
    (r"› ePACS routery › (.+)", r"› ePACS routery › \1", r"› ePACS routers › \1"),
    (r"Heslo musí mať aspoň (\d+) znakov\.", r"Heslo musí mít alespoň \1 znaků.", r"The password must have at least \1 characters."),
]
PATTERNS = [(re.compile(r"^" + p + r"$", re.S), cs, en) for p, cs, en in _P if cs]

_ATTR_RE = re.compile(r'\b(placeholder|title|aria-label|alt)="([^"]*)"')
_NODE_RE = re.compile(r">([^<>]+)<")
_SKIP_RE = re.compile(r"(<(?:script|style|pre|textarea)\b.*?</(?:script|style|pre|textarea)>)", re.S | re.I)
_IDX = {"cs": 0, "en": 1}


_STUCK_RX = re.compile(r"(\S+): (\d+) štúdi[aeí]+ čaká (.+?)(?:, (\d+) pokusov)?(?:\. (.+))?$")


def tr(text: str, lang: str) -> str:
    """Preloží slovenský text (celý reťazec) do jazyka; neznámy text vráti nezmenený."""
    if lang not in _IDX or not text:
        return text
    core = " ".join(text.split())
    if core.endswith(" · ePACS Monitor"):  # titulok stránky
        return tr(core[: -len(" · ePACS Monitor")], lang) + " · ePACS Monitor"
    hit = T.get(core)
    if hit:
        return hit[_IDX[lang]]
    st = _STUCK_RX.match(core)
    if st:
        dest, n, age, tries, why = st.groups()
        age = re.sub(r"(\d+) dní\b", r"\1 days", age) if lang == "en" else age
        out = f"{dest}: {n} " + ("studií čeká " if lang == "cs" else "studies waiting ") + age
        if tries:
            out += f", {tries} " + ("pokusů" if lang == "cs" else "attempts")
        if why:
            out += ". " + tr(why, lang)
        return out
    for rx, cs, en in PATTERNS:
        m = rx.match(core)
        if m:
            out = m.expand(cs if lang == "cs" else en)
            return re.sub(r"(\d+) dní\b", r"\1 days", out) if lang == "en" else out
    return text


def _tr_html_text(raw: str, lang: str) -> str:
    plain = _html.unescape(raw)
    core = " ".join(plain.split())
    if not core:
        return raw
    out = tr(core, lang)
    if out == core:
        return raw
    lead = raw[: len(raw) - len(raw.lstrip())]
    trail = raw[len(raw.rstrip()):]
    return lead + _html.escape(out, quote=False) + trail


def translate_html(page: str, lang: str) -> str:
    if lang not in _IDX:
        return page
    parts = _SKIP_RE.split(page)
    for i, part in enumerate(parts):
        if i % 2 == 1:  # script/style/pre/textarea sa nemenia
            continue
        part = _NODE_RE.sub(lambda m: ">" + _tr_html_text(m.group(1), lang) + "<", part)
        part = _ATTR_RE.sub(lambda m: f'{m.group(1)}="' + _html.escape(tr(_html.unescape(m.group(2)), lang), quote=True) + '"', part)
        parts[i] = part
    return "".join(parts)


def norm_lang(code: str | None) -> str:
    c = (code or "").strip().lower()
    return c if c in LANGS else DEFAULT_LANG
