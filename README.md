# iPhone-Webapp-Tests mit Codex

Der Skill `iphone-webapp` testet eine Webapp in Safari auf einem per USB verbundenen iPhone oder iPad. Ein Agent kann eine Seite öffnen, ein Feld per CSS-Selektor nativ antippen und bei sichtbarer Tastatur den Viewport messen und einen Geräte-Screenshot aufnehmen.

## Aus dem Checkout starten

Mit `uv` in PowerShell die Geräteverbindung prüfen und die verfügbaren Befehle anzeigen:

```powershell
$cli = './iphone-webapp/scripts/iphone.py'
uv run --python 3.14 --script $cli doctor
uv run --python 3.14 --script $cli --help
```

Für den projektübergreifenden Einsatz gehört der vollständige Ordner `iphone-webapp` in das persönliche Codex-Skill-Verzeichnis. Die Geräteeinrichtung und Beispiele für Tastatur, native Taps und Screenshots stehen im [Skill](iphone-webapp/SKILL.md).

## Tests

Die Koordinatenumrechnung lässt sich ohne Gerät prüfen. Der zweite Befehl testet freie, vollständig verdeckte und teilweise verdeckte Felder in einem separaten Safari-Tab auf einem angeschlossenen Gerät.

```powershell
uv run --python 3.14 --with pymobiledevice3==11.72.0 python -m unittest discover -s tests
uv run --python 3.14 --with pymobiledevice3==11.72.0 python tests/device_selector_tap.py
```
