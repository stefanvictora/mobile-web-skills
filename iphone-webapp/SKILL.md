---
name: iphone-webapp
description: Teste die mobile UI einer eigenen Webapp in Safari auf einem per USB verbundenen iPhone oder iPad. Öffne Test-URLs, tippe auf Felder, miss den sichtbaren Viewport mit Bildschirmtastatur und prüfe Layoutänderungen anhand von Geräte-Screenshots.
---

# Mobile UI auf dem iPhone prüfen

Führe das Python-CLI aus diesem Skill im Arbeitsverzeichnis des **zu testenden Projekts** aus. Es verbindet sich für jeden Befehl direkt mit dem Gerät. Auf diesem Windows-PC ist `uv` vorhanden. Ermittle `$cli` relativ zum geladenen `SKILL.md`. Bei der persönlichen Standardinstallation gilt:

```powershell
$cli = Join-Path $env:USERPROFILE '.codex/skills/iphone-webapp/scripts/iphone.py'
uv run --python 3.14 --script $cli doctor
```

Wähle die URL der konkreten Seite im Projekt. Für einen lokalen Devserver müssen iPhone und Rechner einander erreichen können, etwa über dieselbe WLAN-Verbindung und eine LAN-Adresse, auf der der Server lauscht. `localhost` in Safari gehört zum iPhone. Auch eine bestehende Staging-URL funktioniert.

## Tastatur und Layout

Ersetze URL und Selektoren im Beispiel. Verwende ein eindeutiges Texteingabefeld. `--watch` kann mehrfach vorkommen, etwa für den fixierten Footer und seinen Absende-Button.

```powershell
$url = 'https://staging.example.org/checkout'
uv run --python 3.14 --script $cli keyboard $url --field '#email' --watch 'button[type=submit]' --out artifacts/iphone-before.png
```

`keyboard` öffnet oder verwendet den sichtbaren Safari-Tab, verlässt ein bereits fokussiertes Feld für die Ausgangsmessung und fokussiert das Testfeld über WebKit mit emulierter Benutzergeste. Die JSON-Ausgabe enthält `before`, `viewport`, `visualHeightDelta` in CSS-Pixeln und den absoluten PNG-Pfad. Prüfe `focused` und die Elementrechtecke. Öffne das Gerätebild, um Tastatur und Überdeckung tatsächlich zu beurteilen. Auf einem iPad kann eine schwebende Tastatur ein Feld bei unveränderter Viewport-Höhe verdecken.

Nach einer UI-Änderung den sichtbaren Tab mit `reload $url` neu laden und denselben Test mit einem anderen Ausgabepfad wiederholen. Vergleiche Feld, Button und den sichtbaren Platz, bevor du den Fix als verifiziert meldest. Ein neuer Lauf mit demselben PNG-Pfad ersetzt das vorhandene Bild.

## Echte Touch-Eingaben und einzelne Messungen

Für Touch-Handler, überlagerte Trefferflächen und einen Tastaturtest mit echter Eingabe verwende `tap --selector`. Wähle einen eindeutigen CSS-Selektor im Hauptdokument des sichtbaren Safari-Tabs. Miss den Viewport vor und nach dem Tap, wenn du den Einfluss der Tastatur prüfen willst.

```powershell
uv run --python 3.14 --script $cli open $url
uv run --python 3.14 --script $cli viewport $url --watch '#email'
uv run --python 3.14 --script $cli tap $url --selector '#email'
uv run --python 3.14 --script $cli viewport $url --watch '#email'
uv run --python 3.14 --script $cli screenshot $url --out artifacts/iphone-tapped.png
```

Das CLI prüft mehrere Punkte auf der sichtbaren Elementfläche. Eine kurz eingeblendete Markierung im Gerätebild liefert die Panelkoordinaten. Ein erfolgreicher Aufruf bestätigt mit `receipt.hitTarget: true`, dass Safari am Element oder einem seiner Kinder ein vertrauenswürdiges Touch-`pointerdown` empfangen hat.

Bei `target_obscured` nennt `blocker` das Element am ersten geprüften Punkt. `dispatched: false` bedeutet, dass der Agent das Layout untersuchen kann, bevor er erneut tippt. Bei einem Fehler mit `dispatched: true` oder `null` kann die Aktion bereits erfolgt sein, etwa wenn der Tap eine Navigation ausgelöst hat. Prüfe den Zustand vor einem weiteren Tap.

Bei `calibration_failed` mit `markers: 0` prüfe das vollständige Gerätebild. WebKit kann den Tab als sichtbar melden, während auf dem Display die Safari-Tabübersicht geöffnet ist oder ein natives Textmenü den Zielpunkt überlagert. Bringe die Testseite in den Vordergrund, schließe ein überlagerndes Menü und miss den Ausgangszustand erneut. Wenn während der Messung jemand am Gerät tippt, wiederhole den Ablauf ab diesem Zustand.

Für eine Stelle ohne eigenes DOM-Element, etwa in einem Canvas, bleibt `tap $url $x $y` verfügbar. Bestimme die Koordinaten aus einem aktuellen Geräte-Screenshot als Anteile des Panels in nativer Ausrichtung und berücksichtige dabei die Rotation.

## Wenn das Gerät fehlt oder ein Bild ausbleibt

- USB verbinden, Gerät entsperren, dem PC vertrauen und unter *Einstellungen → Apps → Safari → Erweitert* den **Web-Inspector** aktivieren. Wenn mehrere Geräte verbunden sind, wähle mit `--udid ID` vor dem Unterbefehl. Die IDs liefert `uvx --from pymobiledevice3==11.72.0 pymobiledevice3 usbmux list`.
- Für einen neuen Tab braucht Safari eine gewöhnliche geladene Webseite als Ausgangspunkt. `open` lässt sie bestehen. Messungen verwenden die sichtbare, exakte URL einschließlich Pfad, Query und Fragment. Bei Weiterleitungen verwende die endgültige URL.
- Vollständige Gerätebilder und native Taps benötigen den Entwicklermodus und ein eingehängtes Entwickler-Image. Für die Ersteinrichtung bzw. nach einem Neustart steht `uvx --from pymobiledevice3==11.72.0 pymobiledevice3 mounter auto-mount` zur Verfügung. Am iPhone wird die Aktivierung des Entwicklermodus nach einem Neustart bestätigt.
- Für eine Messung mit einem **reinen Webseitenbild** nutze `--image page --out DATEI.png`. Es zeigt den Webinhalt im sichtbaren Viewport. Der Bildtyp steht im JSON unter `screenshot.kind`. Der reguläre Bildtyp `device` erfasst auch die native Tastatur und Safari-Leisten.
