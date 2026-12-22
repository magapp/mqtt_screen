# mqtt_screen

Visar alla topics på en MQTT-broker som ett expanderbart träd i terminalen.

## Installation

Kräver Python 3.9 eller senare.

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

På Windows behövs även `pip install windows-curses` (inte testat).

## Användning

```
.venv/bin/python mqtt_tree.py                      # inställningar från ~/.mqttscreen
.venv/bin/python mqtt_tree.py 192.168.1.10 -u user
.venv/bin/python mqtt_tree.py -t 'hem/#' -t '$SYS/#'
```

| Flagga | Betydelse |
|---|---|
| `host` | brokerns adress |
| `-p`, `--port` | port, standard 1883 (8883 med TLS) |
| `-t`, `--topic` | topicfilter, kan upprepas, standard `#` |
| `-u`, `--user` | användarnamn |
| `--tls`, `--no-tls` | slå på eller av TLS |

`#` omfattar inte brokerns systemtopics. Lägg till `$SYS/#` för att se dem.

## Inställningar

`~/.mqttscreen` skapas vid första starten om den saknas. Flaggor går före filen.

```ini
[mqtt]
host = localhost
port =
tls = no
user =
password =
topics = #
```

- Tom `port` betyder 1883, eller 8883 med TLS.
- Flera filter i `topics` separeras med komma.
- Lösenordet hämtas i ordningen `MQTT_PASSWORD`, filen, fråga vid start.
- Lösenordet lagras i klartext. Filen skapas så att bara du kan läsa den.
- Anges en annan `host` på kommandoraden används inte filens användare och
  lösenord.

## Tangenter

| Tangent | Gör |
|---|---|
| ↑ ↓ eller `k` `j` | flytta markören |
| PgUp, PgDn, Home, End | flytta längre |
| → eller `l` | fäll ut, eller gå till första barnet |
| ← eller `h` | fäll in, eller gå till föräldern |
| Enter, mellanslag | växla grenen |
| `e` / `c` | fäll ut / in allt |
| `q` | avsluta |

## Bra att veta

- MQTT kan inte lista topics. Topics med sparade (retained) meddelanden syns
  direkt, övriga först när någon publicerar på dem.
- Går det inte att ansluta visas orsaken på skärmen, och skriptet försöker igen
  automatiskt.
- Detaljpanelen längst ner kräver minst 18 rader i fönstret.
