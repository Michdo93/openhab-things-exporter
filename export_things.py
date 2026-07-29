#!/usr/bin/env python3
"""
export_things.py
----------------
Liest alle Things aus openHAB über die REST API aus und schreibt
je Binding eine .things-Datei im openHAB-Textformat.

Voraussetzungen:
    pip install python-openhab-rest-client

Verwendung:
    python export_things.py --url http://192.168.1.10:8080 --token oh.xxx...
    python export_things.py --url http://192.168.1.10:8080 --user admin --password secret
    python export_things.py --url http://192.168.1.10:8080 --token oh.xxx... --out ./things
"""

import argparse
import os
import re
import sys
from collections import defaultdict

from openhab import OpenHABClient, Things


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------

def _quote(value: str) -> str:
    """Gibt einen Wert als String in doppelten Anführungszeichen zurück."""
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'


def _format_config_value(value) -> str:
    """Formatiert einen Konfigurationswert für die .things-Syntax."""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return str(value)
    # Strings werden gequotet
    return _quote(str(value))


def _format_configuration(config: dict, indent: str = "        ") -> str:
    """Formatiert einen configuration-Block als Key=Value-Zeilen."""
    if not config:
        return ""
    lines = []
    for key, val in sorted(config.items()):
        lines.append(f"{indent}{key}={_format_config_value(val)}")
    return "\n".join(lines)


def _format_channel(channel: dict) -> str:
    """
    Formatiert einen einzelnen Channel als Textzeile, z. B.:
        Type switch : myChannel "My Label" [ configKey="value" ]
    """
    ch_uid: str = channel.get("uid", "")
    # channelTypeUID z. B. "hue:color" → der Typ-Teil nach dem letzten ':'
    # aber für die Datei brauchen wir den vollen channelTypeUID
    channel_type_uid: str = channel.get("channelTypeUID", "")

    # Lokale Channel-ID = letztes Segment der UID
    ch_id = ch_uid.rsplit(":", 1)[-1] if ":" in ch_uid else ch_uid

    label = channel.get("label", "")
    description = channel.get("description", "")
    kind = channel.get("kind", "STATE")  # STATE oder TRIGGER
    config = channel.get("configuration", {}) or {}

    # Typ-Angabe: wenn channelTypeUID vorhanden, nutzen wir sie
    if channel_type_uid:
        # Format: "bindingId:typeId"
        type_str = channel_type_uid
    else:
        type_str = ch_id

    label_part = f" {_quote(label)}" if label else ""
    description_part = f" [{_quote(description)}]" if description else ""

    config_part = ""
    if config:
        cfg_items = ", ".join(
            f"{k}={_format_config_value(v)}" for k, v in sorted(config.items())
        )
        config_part = f" [{cfg_items}]"

    kind_prefix = "Trigger " if kind == "TRIGGER" else "Type "
    return f"        {kind_prefix}{type_str} : {ch_id}{label_part}{config_part}"


def _extract_binding(thing_uid: str) -> str:
    """
    Extrahiert den Binding-Namen aus einer Thing-UID.
    Format: bindingId:thingTypeId:thingId  → "bindingId"
    """
    parts = thing_uid.split(":")
    return parts[0] if parts else "unknown"


def _thing_to_text(thing: dict) -> str:
    """
    Konvertiert ein Thing-Objekt in das openHAB .things-Textformat.

    Beispiel-Ausgabe:
        Thing hue:bridge:myBridge "Hue Bridge" @ "Keller" [
            ipAddress="192.168.1.2",
            ...
        ] {
            Channels:
                Type color : light1 "Licht 1" [...]
        }
    """
    uid: str = thing.get("UID", "")
    thing_type_uid: str = thing.get("thingTypeUID", "")
    label: str = thing.get("label", "")
    location: str = thing.get("location", "")
    config: dict = thing.get("configuration", {}) or {}
    channels: list = thing.get("channels", []) or []
    bridge_uid: str = thing.get("bridgeUID", "")

    # --- UID zerlegen ---
    # Mögliche Formate:
    #   bindingId:thingTypeId:thingId
    #   bindingId:thingTypeId:bridgeId:thingId  (Thing hinter Bridge)
    uid_parts = uid.split(":")
    binding_id = uid_parts[0] if len(uid_parts) > 0 else ""
    thing_type = uid_parts[1] if len(uid_parts) > 1 else ""
    thing_id = uid_parts[-1] if len(uid_parts) > 1 else uid

    # Ist es eine Bridge?
    is_bridge = thing.get("isBridge", False) or thing_type_uid.lower().endswith("bridge")

    keyword = "Bridge" if is_bridge else "Thing"

    # --- Kopfzeile ---
    label_part = f" {_quote(label)}" if label else ""
    location_part = f" @ {_quote(location)}" if location else ""
    bridge_part = f" ({bridge_uid})" if bridge_uid else ""

    # thingTypeUID ohne Binding-Prefix, falls gleich
    # In .things-Dateien wird die thingTypeUID oft als "typeId" ohne Binding geschrieben,
    # wenn sie im gleichen Binding-Block liegt. Wir schreiben sie vollständig für Klarheit.
    header = f"{keyword} {thing_type_uid} : {thing_id}{label_part}{location_part}{bridge_part}"

    lines = [header]

    # --- Konfigurationsblock ---
    has_config = bool(config)
    has_channels = bool(channels)

    if has_config or has_channels:
        # Konfiguration
        if has_config:
            cfg_lines = []
            for key, val in sorted(config.items()):
                cfg_lines.append(f"    {key}={_format_config_value(val)}")
            config_block = " [\n" + ",\n".join(cfg_lines) + "\n]"
        else:
            config_block = ""

        # Channels
        if has_channels:
            channel_lines = ["    Channels:"]
            for ch in channels:
                channel_lines.append(_format_channel(ch))
            channel_block = " {\n" + "\n".join(channel_lines) + "\n}"
        else:
            channel_block = ""

        # Alles zusammenfügen
        if has_config and has_channels:
            lines[0] = header + config_block + channel_block
        elif has_config:
            lines[0] = header + config_block
        else:
            lines[0] = header + channel_block
    else:
        lines[0] = header + " []"

    return "\n".join(lines)


def _build_binding_files(things: list) -> dict[str, str]:
    """
    Gruppiert Things nach Binding und erzeugt den Dateiinhalt je Binding.
    Gibt ein Dict { binding_id: dateiinhalt } zurück.
    """
    # Things nach Binding gruppieren
    by_binding: dict[str, list] = defaultdict(list)
    for thing in things:
        uid = thing.get("UID", "")
        binding = _extract_binding(uid)
        by_binding[binding].append(thing)

    result = {}
    for binding, thing_list in sorted(by_binding.items()):
        lines = [
            f"// openHAB Things – Binding: {binding}",
            f"// Automatisch generiert von export_things.py",
            "",
        ]

        # Bridges zuerst sortieren, dann normale Things
        bridges = [t for t in thing_list if t.get("isBridge", False)]
        non_bridges = [t for t in thing_list if not t.get("isBridge", False)]

        # Things, die hinter einer Bridge hängen, einrücken
        bridge_uids = {t.get("UID", "") for t in bridges}

        # Separate: Things ohne Bridge-Abhängigkeit (außer Bridges selbst)
        standalone = [
            t for t in non_bridges
            if not t.get("bridgeUID") or t.get("bridgeUID") not in bridge_uids
        ]
        bridge_children = [
            t for t in non_bridges
            if t.get("bridgeUID") and t.get("bridgeUID") in bridge_uids
        ]

        # Bridges mit ihren Kindern zusammen ausgeben
        for bridge in bridges:
            bridge_uid = bridge.get("UID", "")
            lines.append(_thing_to_text(bridge))

            # Kinder dieser Bridge
            children = [t for t in bridge_children if t.get("bridgeUID") == bridge_uid]
            for child in children:
                # Kinder-Things eingerückt ausgeben
                child_text = _thing_to_text(child)
                indented = "\n".join("    " + l for l in child_text.splitlines())
                lines.append(indented)
                bridge_children.remove(child)

            lines.append("")  # Leerzeile nach Bridge-Block

        # Verbleibende Kinder ohne gefundene Bridge
        for thing in bridge_children:
            lines.append(_thing_to_text(thing))
            lines.append("")

        # Standalone-Things
        for thing in standalone:
            lines.append(_thing_to_text(thing))
            lines.append("")

        result[binding] = "\n".join(lines)

    return result


# ---------------------------------------------------------------------------
# Hauptprogramm
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Exportiert openHAB Things in .things-Textdateien (je Binding eine Datei)."
    )
    parser.add_argument(
        "--url",
        required=True,
        help="openHAB-URL, z. B. http://192.168.1.10:8080",
    )
    parser.add_argument(
        "--user",
        default=None,
        help="Benutzername (Basic Auth)",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="Passwort (Basic Auth)",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="API-Token (Token Auth, bevorzugt)",
    )
    parser.add_argument(
        "--out",
        default="./things_export",
        help="Ausgabeverzeichnis für die .things-Dateien (Standard: ./things_export)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Gibt die erzeugten Dateien auf stdout aus, ohne sie zu schreiben.",
    )

    args = parser.parse_args()

    # --- Client initialisieren ---
    if args.token:
        client = OpenHABClient(url=args.url, token=args.token)
    elif args.user and args.password:
        client = OpenHABClient(url=args.url, username=args.user, password=args.password)
    else:
        print(
            "Fehler: Bitte entweder --token oder --user + --password angeben.",
            file=sys.stderr,
        )
        sys.exit(1)

    # --- Things abrufen ---
    print(f"Verbinde mit {args.url} …")
    things_api = Things(client)

    try:
        all_things = things_api.getThings(summary=False)
    except Exception as exc:
        print(f"Fehler beim Abrufen der Things: {exc}", file=sys.stderr)
        sys.exit(1)

    if not all_things:
        print("Keine Things gefunden.")
        return

    print(f"{len(all_things)} Thing(s) gefunden.")

    # --- Dateien erzeugen ---
    binding_files = _build_binding_files(all_things)

    if args.dry_run:
        for binding, content in binding_files.items():
            print(f"\n{'='*60}")
            print(f"  Datei: {binding}.things")
            print(f"{'='*60}")
            print(content)
        return

    # Ausgabeverzeichnis anlegen
    os.makedirs(args.out, exist_ok=True)

    for binding, content in binding_files.items():
        filename = os.path.join(args.out, f"{binding}.things")
        with open(filename, "w", encoding="utf-8") as fh:
            fh.write(content)
        print(f"  → {filename} ({content.count(chr(10))} Zeilen)")

    print(f"\nFertig. {len(binding_files)} Datei(en) in '{args.out}' geschrieben.")


if __name__ == "__main__":
    main()
