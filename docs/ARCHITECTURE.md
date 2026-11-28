# Architektúra

```
prehliadač ──HTTPS──> FastAPI (web/app.py) ──> SQLite (db.py)
                                   ▲
collector thread (každých 20 s) ───┘  ← PlaywrightDriver → web rozhranie routera (iba čítanie)
        └─ evaluate_alerts → mailer.process (upozornenia, súhrny)
supervisor.py ── reštartuje server (kód 3 = plánovaný reštart po výmene certifikátu / portu)
```

## Zber
Webové rozhranie routera je GWT/SmartClient; jeho RPC je viazané na verziu, preto zber číta **DOM tabuliek**
v bezhlavom Chromiu (`collector/drivers.py`, `EXTRACT_JS` posúva zoznam kvôli virtualizácii). Klikajú sa iba záložky
a riadky cieľov na výber. Nič sa nemení ani nemaže. Prihlasovacie údaje routerov sú v DB šifrované (Fernet, kľúč
`secret.key` v dátovom adresári).

## Upozornenia
- `stuck`: položka vo Forward Cache staršia ako `stuck_hours` daného routera; dôvod sa dopĺňa z logu
  (napr. *reject 7: AE title cieľa nerozpoznaný*) a počet pokusov.
- `router_down`: 3 po sebe idúce zlyhania zberu.
Upozornenie sa po zmiznutí príčiny automaticky uzavrie; opakované e-maily podľa nastavenia.

## Bezpečnosť
scrypt hashe hesiel (min. 12 znakov), podpísané cookie + CSRF, limit 5 neúspešných prihlásení / 10 min,
API tokeny (ukladá sa iba hash), oprávnenia podľa roly, rozsah recepcie podľa (router, pracovisko),
bezpečnostné hlavičky, mená pacientov maskované pre roly bez oprávnenia `names`.

## Testovanie
- `pytest` (Linux aj Windows): parser, bezpečnosť a roly, certifikáty, e-mail (SMTP SSL/STARTTLS, vlastná CA), vyhľadávanie,
  štatistiky, **integračné testy** (beh servera pod dohliadačom, výmena certifikátu a portu), **zber cez skutočný prehliadač** proti
  simulovanej stránke routera (`tests/mock_router.py`).
- GitHub Actions (`.github/workflows/windows.yml`) na Windows: syntax skriptov, hľadanie/inštalácia Pythonu, plná inštalácia
  vrátane Chromia, aktualizácia, zmena portu, odinštalovanie, tiché spustenie `.exe`, odinštalovanie.

## Známe obmedzenia
1. **Zber nebol testovaný proti reálnemu routeru** (z vývojového prostredia nie je dosiahnuteľný). Ovládač je overený iba
   na simulovanej stránke (`tests/mock_router.py`). Selektory, názvy záložiek a mapovanie stĺpcov (`HEADER_MAP`) treba overiť
   na cieľovom serveri.
2. Mapovanie `source_to_direction` (história → prijaté, „received“ → odoslané, „sent“ → odoslané) je odhad a treba ho
   potvrdiť na reálnych dátach (konfigurovateľné v `config.json`).
3. Čistá inštalácia Pythonu na stroji bez Pythonu sa v CI otestovať nedá (runner ho má); overené je sťahovanie a záloha.
4. Presmerovanie HTTP → HTTPS nie je implementované.
5. Stav firewallu sa v administrácii iba zobrazuje, nemení sa z webu (na to slúži `set-port.cmd`).
