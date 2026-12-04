# Journalens Server

Zelf gehoste opslag voor de app **Journalens**. De app bewaart standaard alles in iCloud; deze server heb je alleen nodig als je je dagboeken op eigen apparatuur wilt hebben.

Eén container, een SQLite-database en je foto's in één map. Er is geen webinterface: je gebruikt de app.

## Installeren

1. Maak een map, bijvoorbeeld `journalens`, en zet daarin [`docker-compose.yaml`](docker-compose.yaml).
2. Vul `ADMIN_PASSWORD` in.
3. Start:

```bash
docker compose up -d
```

4. Controleer of hij draait: `http://<server>:8000/health` geeft `{"status":"ok"}`.

## De app koppelen

1. Open in Journalens **Instellingen**.
2. Tik zeven keer op het versienummer onderaan; de serverinstellingen verschijnen.
3. Vul het adres van je server in en log in.

Bestaande dagboeken in iCloud worden niet naar de server gekopieerd.

### HTTPS of HTTP

- **Aanbevolen:** zet de server achter een reverse proxy met HTTPS en vul in de app `https://journal.example.com` in. Laat `COOKIE_SECURE` op `"true"`. Sta in de proxy grote uploads toe (foto's en imports).
- **Alleen thuis, zonder HTTPS:** zet `COOKIE_SECURE` op `"false"` en vul in de app `http://<ip-adres>:8000` in. Dit werkt met een IP-adres of een `.local`-naam. Stel de server zo niet open naar internet.

## Instellingen

| Variabele | Standaard | Betekenis |
|---|---|---|
| `ADMIN_USERNAME` | `admin` | Gebruikersnaam. |
| `ADMIN_PASSWORD` | – | Wachtwoord bij de eerste start. Daarna wijzig je het in de app. |
| `PHOTON_URL` | leeg | [Photon](https://github.com/komoot/photon)-server voor plaatsnamen en plaatsen zoeken. |
| `DEFAULT_TIMEZONE` | `Europe/Amsterdam` | Voor foto's en notities zonder tijdzone. |
| `COOKIE_SECURE` | `true` | `false` voor verbinden via http. |
| `JWT_SECRET` | automatisch | Ondertekent de sessie; wordt anders aangemaakt in `data/jwt_secret`. |

Een andere poort: wijzig het linkergetal, bijvoorbeeld `"3000:8000"`.

### Wat de server naar buiten stuurt

- Met een openbare Photon, zoals `https://photon.komoot.io`: de coördinaten van je foto's en je zoektermen. Gebruik die met mate, of draai je eigen Photon.
- Voor het weer bij een notitie met locatie: coördinaten en datum naar [Open-Meteo](https://open-meteo.com).

## Wat kan de server

Dagboeken, notities met foto's, tags, locaties (hernoemen en samenvoegen), "Op deze dag", reeksen en statistieken, weer, Day One-import, import uit Apple Dagboek (via de app), export (Day One-zip of JSON), profielfoto en wachtwoord wijzigen. Eén gebruiker. Herinneringen regelt de app zelf.

**Grote Day One-import:** zet de map `photos/` uit de export in `data/import-data/photos/` en upload in de app alleen het JSON-bestand.

## Back-up en bijwerken

Alles staat in `data/`. Voor een back-up: stop de container, kopieer de map, start weer.

```bash
docker compose pull && docker compose up -d
```

De database wordt bij het starten vanzelf bijgewerkt.

## Overstappen van de eerdere webapp

De server gebruikt dezelfde database en fotomappen. Stop de oude containers, maak een kopie van de oude `data`-map en koppel die als `/data`. Je gebruikersnaam en wachtwoord blijven gelijk.

## Ontwikkelen

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/pytest
```

```bash
DATA_DIR=./data ADMIN_PASSWORD=test COOKIE_SECURE=false .venv/bin/uvicorn app.main:app
```
