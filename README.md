# ePACS Monitor

Webová aplikácia, ktorá číta údaje z webových rozhraní DICOM routerov (história prenosov, Forward Cache, logy)
a poskytuje prehľad štatistík, detail každého routera, upozornenia, RSS, JSON API a e-mailové súhrny.

- **Role:** admin, laborant, marketing, ekonóm, recepcia (recepcii sa prideľujú konkrétne routery a pracoviská)
- **Forward Cache:** zaseknuté zásielky (cieľ s problémom) sa zobrazia ako upozornenie aj s dôvodom z logu
- **Štatistiky:** prehľad za obdobie, detail routera, vyhľadávanie pacienta a **štatistika podľa odosielateľov/príjemcov** (záložka *Podľa pracovísk*, `/api/v1/routers/{aet}/senders`)
- **Výstupy:** webové rozhranie, `/api/v1/*`, `/rss/*.xml`, e-mail cez SMTP SSL (465) alebo STARTTLS
- **HTTPS:** pri inštalácii vzniká samopodpísaný certifikát, vlastný (.pfx alebo PEM + kľúč) sa nahrá v administrácii
- Pacientske mená sa ukladajú iba ak je to zapnuté (`store_patient_names`) a nikdy nejdú do e-mailov ani RSS

> Repozitár je verejný: žiadne skutočné názvy pracovísk, domén ani IP adresy sa sem nesmú dostať.
> Aktivujte kontrolu: `git config core.hooksPath .githooks` a vytvorte lokálny `denylist.local.txt` (je v `.gitignore`).

## Grafický inštalátor (Inno Setup)

`RouterMonitor-Setup-<verzia>.exe` (zostavuje ho GitHub Actions, artefakt `RouterMonitor-Setup`, alebo `installer\inno\build.ps1`) vedie
sprievodcom: priečinok, názov servera, port, adresa, účet administrátora. Tichá inštalácia pre skripty:

```
RouterMonitor-Setup-0.5.0.exe /VERYSILENT /SUPPRESSMSGBOXES /Host=monitor.example.local /Port=8448 /AdminUser=admin /AdminPassword=...
unins000.exe /VERYSILENT [/RemoveData]
```

Ak sa Chromium nedá stiahnuť (zablokovaná sieť), inštalátor použije nainštalovaný Microsoft Edge alebo Google Chrome
(alebo zadajte `/Browser="C:\...\msedge.exe"`, resp. `-BrowserExecutable` pri konzolovej inštalácii). Port zmenený v administrácii
si dohliadač pri štarte sám zosúladí s pravidlom firewallu.

## Inštalácia na Windows (Server 2019/2022/2025, Windows 10/11)

```
installer\install.cmd
installer\install.cmd -Hostname monitor.example.local -Port 8448 -BindAddress 0.0.0.0
installer\install.cmd -NonInteractive -AdminPassword "Dlhe-heslo-123"
```

Skript si sám vyžiada práva správcu a spustí PowerShell s `ExecutionPolicy Bypass`, takže nie je potrebné nič
prepínať. Ak niečo chýba, dotiahne a nastaví to: Python 3.11+, virtuálne prostredie, závislosti, prehliadač Chromium.
Ďalej nastaví dátový adresár (`%ProgramData%\RouterMonitor`, prístup iba SYSTEM a Administrators), konfiguráciu,
databázu, administrátora (heslo sa vypíše raz), samopodpísaný certifikát, **výnimku firewallu pre TCP port
na všetkých profiloch a zo všetkých sietí** a plánovanú úlohu `RouterMonitor` (pri štarte systému, účet SYSTEM,
automatický reštart). Na konci skontroluje `/healthz`.

| Skript | Účel |
|---|---|
| `installer\install.cmd` | inštalácia / opätovná inštalácia (dáta sa zachovajú) |
| `installer\update.cmd` | aktualizácia po `git pull` |
| `installer\set-port.cmd -Port 9443` | zmena portu + firewall pravidla |
| `installer\uninstall.cmd [-RemoveData]` | odinštalovanie |
| `<install>\rmctl.cmd admin --username admin` | reset hesla administrátora, `collect`, `cert` |

Predvolený port je **8448**. Log inštalácie: `%TEMP%\routermon-install.log`, logy aplikácie: `<data>\logs`.

## Vývoj a testy

```
pip install -e . pytest httpx
pytest
ROUTERMON_CONFIG=/tmp/rm/config.json python -m routermon.cli init && python -m routermon.cli demo
```

Ovládač `fixture` (v `config.json` `"driver": "fixture"`) umožňuje vývoj bez routera; `demo` naplní syntetické dáta.

## Čo ešte nie je overené

Pozri [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), časť „Známe obmedzenia“. Najdôležitejšie: zber z reálneho routera
(DOM prehliadača) a inštalátor pre Windows neboli v tomto prostredí spustené.

## Roly a oprávnenia

Roly: admin, laborant, lekár, marketing, ekonóm, recepcia. V **Správa → Používatelia** je klikacia matica oprávnení (čo rola vidí) a prepínač
„Vidí len pridelené pracoviská“ (predvolene recepcia a lekár). Routery a pracoviská sa prideľujú pri každom používateľovi
(Upraviť). Admin má vždy všetko. „Obnoviť predvolené“ vráti pôvodné nastavenie.
