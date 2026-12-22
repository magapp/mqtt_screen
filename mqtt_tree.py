#!/usr/bin/env python3
"""Visar alla topics på en MQTT-broker som ett expanderbart träd i terminalen.

Installation:  pip install "paho-mqtt>=2"
Exempel:       python3 mqtt_tree.py 192.168.1.10 -u user

Standardvärden läses från ~/.mqttscreen, som skapas om den saknas.
Flaggor på kommandoraden går före filen.
"""
import argparse
import configparser
import curses
import getpass
import json
import locale
import os
import queue
import sys
import time

import paho.mqtt.client as mqtt

HELP = "↑↓ flytta  ←→ fäll in/ut  Enter växla  e/c alla ut/in  PgUp/PgDn  q avsluta"
DETAIL_ROWS = 8  # avdelare + detaljer om markerad topic
CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".mqttscreen")
DEFAULT_CONFIG = """\
# Inställningar för mqtt_tree.py
[mqtt]
host = localhost
# Tom port betyder 1883, eller 8883 med tls
port =
tls = no
user =
# Tomt lösenord: miljövariabeln MQTT_PASSWORD används, annars frågar skriptet
password =
# Flera topicfilter separeras med komma, t.ex. #, $SYS/#
topics = #
"""


def load_config():
    """Läs ~/.mqttscreen och skapa den först om den saknas."""
    try:
        # Bara ägaren får läsa filen, eftersom den kan innehålla lösenord
        fd = os.open(CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    except OSError as exc:
        print("Kunde inte skapa %s: %s" % (CONFIG_PATH, exc), file=sys.stderr)
    else:
        with open(fd, "w", encoding="utf-8") as config_file:
            config_file.write(DEFAULT_CONFIG)
        print("Skapade %s" % CONFIG_PATH)

    config = configparser.ConfigParser(interpolation=None)
    config.read_string(DEFAULT_CONFIG)
    try:
        config.read(CONFIG_PATH, encoding="utf-8")
        section = config["mqtt"]
        port = section["port"].strip()
        return {
            "host": section["host"].strip() or "localhost",
            "port": int(port) if port else None,
            "tls": section.getboolean("tls"),
            "user": section["user"].strip(),
            "password": section["password"],
            "topics": [t.strip() for t in section["topics"].split(",")
                       if t.strip()] or ["#"],
        }
    except (OSError, ValueError, configparser.Error) as exc:
        sys.exit("Fel i %s: %s" % (CONFIG_PATH, exc))


class Node:
    def __init__(self, name, parent=None):
        self.name = name
        self.parent = parent
        self.children = {}
        self.expanded = False
        self.payload = None  # None = inget meddelande på just denna nivå
        self.retained = False
        self.updated = 0.0
        self.count = 0  # meddelanden i noden och alla undergrenar
        self.topics = 0  # antal topics i noden och alla undergrenar

    @property
    def path(self):
        parts = []
        node = self
        while node.parent is not None:
            parts.append(node.name)
            node = node.parent
        return "/".join(reversed(parts))

    def add(self, msg):
        """Lägg in ett meddelande; anropas på rotnoden."""
        chain = [self]
        for part in msg.topic.split("/"):
            node = chain[-1]
            if part not in node.children:
                node.children[part] = Node(part, node)
            chain.append(node.children[part])
        leaf = chain[-1]
        is_new = leaf.payload is None
        leaf.payload = msg.payload
        leaf.retained = msg.retain
        leaf.updated = time.time()
        for node in chain:
            node.count += 1
            node.topics += is_new

    def visible(self, depth=0):
        """Alla synliga undernoder som (nod, djup), i visningsordning."""
        rows = []
        for name in sorted(self.children, key=lambda n: (n.lower(), n)):
            child = self.children[name]
            rows.append((child, depth))
            if child.expanded:
                rows.extend(child.visible(depth + 1))
        return rows

    def set_expanded(self, value):
        for child in self.children.values():
            child.expanded = value and bool(child.children)
            child.set_expanded(value)


def clean(text):
    """Ta bort styrtecken som annars förstör skärmen."""
    return "".join(c if c.isprintable() else " " for c in text)


def payload_text(payload, pretty=False):
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return "<binärt, %d byte> %s" % (len(payload), payload[:64].hex(" "))
    if pretty:
        try:
            data = json.loads(text)
            if isinstance(data, (dict, list)):
                return json.dumps(data, indent=2, ensure_ascii=False)
        except (ValueError, RecursionError):
            pass
    return text


class App:
    def __init__(self, messages, status, broker):
        self.messages = messages
        self.status = status
        self.broker = broker
        self.root = Node("")
        self.selected = None
        self.top = 0
        self.error_attr = 0

    def put(self, scr, y, x, text, attr=0):
        height, width = scr.getmaxyx()
        if 0 <= y < height and 0 <= x < width - 1:
            try:
                scr.addnstr(y, x, clean(text), width - x - 1, attr)
            except curses.error:
                pass

    def drain(self):
        # Begränsa per varv så att tangenterna svarar även vid hög trafik
        for _ in range(5000):
            try:
                self.root.add(self.messages.get_nowait())
            except queue.Empty:
                return

    def handle_key(self, key, rows, page):
        """Returnerar False när programmet ska avslutas."""
        if key in (ord("q"), ord("Q")):
            return False
        if not rows:
            return True
        nodes = [node for node, _ in rows]
        node = self.selected
        i = nodes.index(node)
        if key in (curses.KEY_UP, ord("k")):
            i -= 1
        elif key in (curses.KEY_DOWN, ord("j")):
            i += 1
        elif key == curses.KEY_PPAGE:
            i -= page
        elif key == curses.KEY_NPAGE:
            i += page
        elif key == curses.KEY_HOME:
            i = 0
        elif key == curses.KEY_END:
            i = len(nodes) - 1
        elif key in (curses.KEY_RIGHT, ord("l")):
            if node.children and node.expanded:
                i += 1  # redan öppen: gå till första barnet
            else:
                node.expanded = bool(node.children)
        elif key in (curses.KEY_LEFT, ord("h")):
            if node.expanded:
                node.expanded = False
            elif node.parent is not self.root:
                self.selected = node.parent
            return True
        elif key in (10, 13, curses.KEY_ENTER, ord(" ")):
            node.expanded = bool(node.children) and not node.expanded
        elif key == ord("e"):
            self.root.set_expanded(True)
        elif key == ord("c"):
            while node.parent is not self.root:
                node = node.parent
            self.root.set_expanded(False)
            self.selected = node
            return True
        self.selected = nodes[max(0, min(i, len(nodes) - 1))]
        return True

    def draw(self, scr, rows, body, details):
        height, width = scr.getmaxyx()
        scr.erase()
        header = " %s  [%s]  %d topics, %d meddelanden" % (
            self.broker, self.status["text"], self.root.topics, self.root.count)
        error = self.status["error"]
        self.put(scr, 0, 0, header.ljust(width),
                 curses.A_REVERSE | (self.error_attr if error else 0))

        if not rows and error:
            self.put(scr, 2, 2, "Kan inte ansluta till MQTT-brokern %s"
                     % self.broker, self.error_attr | curses.A_BOLD)
            self.put(scr, 3, 2, "Orsak: " + error)
            self.put(scr, 5, 2, "Försöker igen automatiskt. Inställningar "
                     "finns i %s" % CONFIG_PATH, curses.A_DIM)
        elif not rows:
            self.put(scr, 2, 2, "Väntar på meddelanden …", curses.A_DIM)
        now = time.time()
        for y, (node, depth) in enumerate(rows[self.top:self.top + body], 1):
            icon = "▼" if node.expanded else "▶" if node.children else " "
            line = "%s%s %s" % ("  " * depth, icon, node.name or "(tom nivå)")
            if node.children:
                line += "  (%d)" % node.topics
            if node.payload is not None:
                line += " = " + payload_text(node.payload[:1000])
            attr = curses.A_BOLD if now - node.updated < 1 else 0
            if node is self.selected:
                attr |= curses.A_REVERSE
                line = line.ljust(width)
            self.put(scr, y, 0, line, attr)

        if details and self.selected:
            node = self.selected
            y = body + 1
            self.put(scr, y, 0, "─" * width, curses.A_DIM)
            self.put(scr, y + 1, 0, node.path, curses.A_BOLD)
            if node.payload is None:
                self.put(scr, y + 2, 0, "Gren med %d topics" % node.topics)
            else:
                info = "%s  %d byte%s" % (
                    time.strftime("%H:%M:%S", time.localtime(node.updated)),
                    len(node.payload), "  retained" if node.retained else "")
                self.put(scr, y + 2, 0, info, curses.A_DIM)
                lines = payload_text(node.payload, pretty=True).splitlines()
                room = details - 3
                if len(lines) > room:
                    lines = lines[:room - 1] + ["…"]
                for n, text in enumerate(lines):
                    self.put(scr, y + 3 + n, 0, text)
        self.put(scr, height - 1, 0, HELP.ljust(width), curses.A_REVERSE)
        scr.refresh()

    def run(self, scr):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        if curses.has_colors():
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_RED, -1)
            self.error_attr = curses.color_pair(1)
        scr.timeout(200)
        while True:
            self.drain()
            height, _ = scr.getmaxyx()
            details = DETAIL_ROWS if height >= 18 else 0
            body = max(1, height - 2 - details)
            rows = self.root.visible()
            if rows:
                if self.selected is None:
                    self.selected = rows[0][0]
                i = next(n for n, (node, _) in enumerate(rows)
                         if node is self.selected)
                self.top = min(max(self.top, i - body + 1), i)
                self.top = max(0, min(self.top, len(rows) - body))
            self.draw(scr, rows, body, details)
            key = scr.getch()
            if key != -1 and not self.handle_key(key, rows, body):
                return


def main():
    parser = argparse.ArgumentParser(
        description="Visa MQTT-topics som ett expanderbart träd.",
        epilog="Standardvärden läses från %s." % CONFIG_PATH)
    parser.add_argument("host", nargs="?")
    parser.add_argument("-p", "--port", type=int,
                        help="standard 1883, eller 8883 med --tls")
    parser.add_argument("-t", "--topic", action="append",
                        help="filter, kan upprepas (standard: #)")
    parser.add_argument("-u", "--user", help="lösenord tas från MQTT_PASSWORD, "
                        "inställningsfilen eller frågas efter")
    parser.add_argument("--tls", action=argparse.BooleanOptionalAction)
    args = parser.parse_args()
    config = load_config()

    host = args.host or config["host"]
    tls = config["tls"] if args.tls is None else args.tls
    port = args.port or config["port"] or (8883 if tls else 1883)
    if not 0 < port < 65536:
        sys.exit("Ogiltig port: %d" % port)
    topics = args.topic or config["topics"]
    # Skicka inte sparade inloggningsuppgifter till en annan broker
    same_host = host == config["host"]
    user = args.user or (config["user"] if same_host else "")
    password = os.environ.get("MQTT_PASSWORD")
    if password is None and same_host and user == config["user"]:
        password = config["password"] or None

    locale.setlocale(locale.LC_ALL, "")
    messages = queue.Queue()
    # error är None när allt är bra, annars orsaken till att vi inte är anslutna
    status = {"text": "ansluter", "error": None}

    def fail(error):
        status.update(text="EJ ANSLUTEN: " + error, error=error)

    def on_connect(client, userdata, flags, reason, properties):
        if reason.is_failure:
            fail("brokern nekade anslutningen (%s)" % reason)
        else:
            status.update(text="ansluten", error=None)
            client.subscribe([(topic, 0) for topic in topics])

    def on_subscribe(client, userdata, mid, reasons, properties):
        if any(reason.is_failure for reason in reasons):
            status["text"] = "prenumeration nekad"

    def on_disconnect(client, userdata, flags, reason, properties):
        # Behåll en mer exakt felorsak om det redan finns en
        if status["error"] is None:
            fail("anslutningen bröts (%s)" % reason)

    def on_connect_fail(client, userdata):
        # paho anropar oss inifrån sin except-sats, så orsaken går att hämta
        fail(str(sys.exc_info()[1] or "brokern svarar inte"))

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_disconnect = on_disconnect
    client.on_connect_fail = on_connect_fail
    client.on_message = lambda c, u, msg: messages.put(msg)
    client.reconnect_delay_set(1, 30)
    if user:
        if password is None:
            password = getpass.getpass("Lösenord: ")
        client.username_pw_set(user, password)
    if tls:
        client.tls_set()

    client.connect_async(host, port)
    client.loop_start()
    try:
        curses.wrapper(App(messages, status, "%s:%d" % (host, port)).run)
    except KeyboardInterrupt:
        pass
    finally:
        # Utan anslutning kan loop_stop() vänta länge på nästa försök; tråden är
        # en daemon och dör ändå med programmet
        connected = client.is_connected()
        client.disconnect()
        if connected:
            client.loop_stop()


if __name__ == "__main__":
    main()
