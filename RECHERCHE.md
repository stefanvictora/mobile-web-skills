# Mobile Webapps unter Windows auf echten Apple-Geräten testen

Stand 8. Dezember 2026. Auf dem angeschlossenen iPhone konnte der Agent unter Windows die **iOS-Bildschirmtastatur öffnen und den sichtbaren Viewport messen**. Dafür genügten ein regulärer Safari-Tab, Web Inspector und `pymobiledevice3` 11.72.0. Der Entwicklermodus des iPhones war ausgeschaltet. Ein eigener Protokollübersetzer, ein Mac und ein Inspect-Konto waren für diesen Versuch entbehrlich. [Testformular](https://www.selenium.dev/selenium/web/web-form.html) · [Verwendete Bridge](https://pypi.org/project/pymobiledevice3/11.72.0/)

## Messung auf dem angeschlossenen iPhone

Gerätekennung des Modells `iPhone14,2`, iOS 27.2.1. Der Agent wählte das Selenium-Testformular per exakter URL, fokussierte das erste Textfeld mit `Runtime.evaluate` und dem CDP-Parameter `userGesture: true` und las 1,2 Sekunden später den Tab erneut aus. Die Bridge übersetzt den Parameter in WebKits `emulateUserGesture`. Der Nutzer bestätigte die sichtbare Systemtastatur sowohl beim manuellen Vergleich als auch nach dem automatisierten Lauf auf der neu geladenen Seite. [Testformular](https://www.selenium.dev/selenium/web/web-form.html) · [WebKit-Protokoll](https://github.com/WebKit/WebKit/blob/main/Source/JavaScriptCore/inspector/protocol/Runtime.json) · [Bridge-Implementierung](https://github.com/doronz88/pymobiledevice3/blob/a1ee42ac841d280f3b06fddaf49b6c549e3be811/pymobiledevice3/services/web_protocol/cdp_target.py)

| Zustand | Fokus | Layout-Höhe | `innerHeight` | `visualViewport.height` |
| --- | --- | ---: | ---: | ---: |
| Ausgangszustand | BODY | 699 | 699 | 699 |
| Nach Fingertipp | INPUT | 699 | 699 | 369 |
| Nach programmgesteuertem Verlassen des Felds | BODY | 699 | 699 | 699 |
| Nach Neuladen und erneutem Fernfokus durch den Agenten | INPUT | 699 | 699 | 369 |

Alle Maße in CSS-Pixeln. Die Breite betrug 390, der Zoomfaktor 1. Für diesen Test blieben bei geöffneter Tastatur **330 CSS-Pixel weniger sichtbare Höhe**. Wer bei der Prüfung nur `innerHeight` betrachtet, übersieht die Änderung vollständig. Der Test deckt die Tastatur beim Fokus eines normalen Textfelds ab. Für Tap-Handler, Wischgesten und verdeckte Elemente braucht es weitere Prüfungen. Ein iPad wurde nicht angeschlossen.

## Den Test wiederholen

Auf diesem PC ist die offizielle Store-App **Apple-Geräte** von Apple Inc. installiert. Nach ihrem ersten Start erkannte `pymobiledevice3` das entsperrte iPhone per USB. Auf dem iPhone den Web-Inspector unter *Einstellungen → Apps → Safari → Erweitert* einschalten und die gewünschte Seite im normalen Safari öffnen. Eine lokal entwickelte Webapp braucht eine vom iPhone erreichbare URL, etwa die LAN-Adresse des Entwicklungsrechners. Für den ersten Versuch eignet sich das öffentliche Selenium-Formular. [Apple-Geräte](https://apps.microsoft.com/detail/9np83lwlpz9k) · [Testformular](https://www.selenium.dev/selenium/web/web-form.html)

Im ersten PowerShell-Fenster die Bridge starten. Der Befehl nutzt das auf diesem PC vorhandene `uv` und die getestete Version im Toolcache. Bei mehreren Geräten mit `--udid` das Ziel auswählen. Strg+C beendet die Bridge.

```powershell
uvx --from pymobiledevice3==11.72.0 --python 3.14 pymobiledevice3 webinspector cdp --host 127.0.0.1 --port 9222
```

In einem zweiten Fenster im Projektverzeichnis ausführen. Das Feld sollte zu Beginn keinen Fokus haben. Der Agent bekommt JSON mit Fokus, Feld- und Buttonposition, Scrollposition, Zoom und beiden Viewports. Das Feld bleibt für die anschließende Sichtprüfung fokussiert. Ohne `--focus` liefert das Skript einen einzelnen Messpunkt. Für weitere Webapps URL und CSS-Selektoren ersetzen. Bei abweichendem Bridge-Port lässt er sich über `IOS_CDP_PORT` angeben.

```powershell
node viewport.mjs 'https://www.selenium.dev/selenium/web/web-form.html' --focus 'input[name="my-text"]' 'button[type="submit"]'
```

## Befund zur lokal installierten Inspect-App

Die Windows-Installation enthält Inspect 3.3.3 als Electron-App. Direkt lesbar waren das Manifest und das Hauptprogramm `out/main/index.js` im Archiv `resources/app.asar`. Im Hauptprogramm stehen die Protokollbezeichner `usbmux`, `com.apple.webinspector`, `_rpc_reportIdentifier:`, `_rpc_forwardSocketData:`, `WIRSocketDataKey` und `Target.sendMessageToTarget`. Dafür genügte eine statische Untersuchung des ASAR-Archivs. Ghidra wurde nicht eingesetzt. Die Bezeichner sind statische Indizien. Die eigenständige Verbindung zum Gerät haben wir mit der Open-Source-Bridge praktisch nachgewiesen. Lokales Inspect-Archiv unter `%LOCALAPPDATA%/Programs/inspectdotdev-app/resources/app.asar` · [Öffentliche Implementierung der Web-Inspector-Kommunikation](https://github.com/doronz88/pymobiledevice3/blob/a1ee42ac841d280f3b06fddaf49b6c549e3be811/pymobiledevice3/services/webinspector.py)

Der Agent sendet CDP-Befehle an die lokale Bridge. Sie übersetzt sie in WebKit-Nachrichten und sendet diese über Apples gepaarte USB-Verbindung an den ausgewählten Tab. Die Antworten laufen auf demselben Weg zurück. Damit kann ein Agent mit Shell-Zugang das Messskript direkt ausführen. Für weitergehende Browseraktionen kann ein CDP-Client denselben Endpunkt verwenden. [Architektur und Beispiele](https://doronz88.github.io/pymobiledevice3/master/guides/webview-debugging/)

## Was Inspect und Safari WebDriver abdecken

| Zugang | Aussage für den Tastaturtest |
| --- | --- |
| Inspect.dev unter Windows | Inspect verbindet einen lokalen CDP-Client mit dem Gerät und liefert DOM, Konsole, Netzwerk und Seitenbilder. Laut eigener Funktionsmatrix erzeugen Klicks, Formular- und Texteingaben synthetische DOM-Ereignisse. Ein erfolgreicher Klick belegt damit nur das Verhalten der Webseite unter dieser Eingabe. [Inspect-Funktionsmatrix](https://docs.inspect.dev/developers/mcp#ioswebkit-capability-matrix) |
| `pymobiledevice3 webinspector cdp` | Playwright und Puppeteer können einen geöffneten Safari-Tab beobachten und bedienen. Die Bridge setzt CDP-Mausklicks per JavaScript im Tab um. Der getestete Fernfokus eignet sich für den Tastatur-Layoutfall. Für einen Test der Touch-Verarbeitung vom physischen Bildschirm bis zum DOM bietet der Gerätedienst einen zusätzlichen Eingabekanal. [Bridge-Anleitung](https://doronz88.github.io/pymobiledevice3/master/guides/webview-debugging/) · [Implementierung der CDP-Mausereignisse](https://github.com/doronz88/pymobiledevice3/blob/master/pymobiledevice3/services/web_protocol/cdp_target.py#L2933-L2959) |
| Safari WebDriver / Remote Automation | Apples `safaridriver` nutzt für iOS einen angeschlossenen Mac. WebKit setzt Touch-Aktionen im Automationsfenster über den iOS-Touchgenerator um, dokumentiert aber ausdrücklich die Unterdrückung der Bildschirmtastatur in WebDriver-Sitzungen. Auch `webinspector js-shell --automation` startet eine solche gesonderte Safari-Sitzung. [Apple-Einrichtung](https://developer.apple.com/documentation/safari-developer-tools/ios-enabling-webdriver) · [WebKit zur Bildschirmtastatur](https://webkit.org/blog/9395/webdriver-is-coming-to-safari-in-ios-13/) · [Touchgenerator](https://github.com/WebKit/WebKit/blob/main/Source/WebKit/UIProcess/Automation/ios/WebAutomationSessionIOS.mm#L188-L207) · [Sitzungsarten](https://doronz88.github.io/pymobiledevice3/master/guides/webview-debugging/) |

## Erweiterung für native Gesten und Gerätebilder

1. **Auf das Gerät tippen.** Bei verfügbarer Entwicklerdisk und aktivem Entwicklermodus liefert `pymobiledevice3 developer core-device hid tap 0.5 0.5` einen Touch in der Bildschirmmitte. Der Befehl existiert seit v11.69.0. Beide Zahlen sind Anteile des physischen Panels in dessen ursprünglicher Ausrichtung. Für das konkrete Formularfeld die Position am Gerätebild bestimmen und bei gedrehtem Gerät `currentOrientation` berücksichtigen. Ein DOM-Rechteck liegt in CSS-Koordinaten und enthält weder die Safari-Leisten noch die Position des iPad-Fensters. Vor einem Durchlauf die verfügbaren Dienste am konkreten Gerät prüfen. [HID-Release](https://github.com/doronz88/pymobiledevice3/releases/tag/v11.69.0) · [Koordinatensystem](https://github.com/doronz88/pymobiledevice3/releases/tag/v11.69.1) · [Voraussetzungen und verfügbare Gerätedienste](https://doronz88.github.io/pymobiledevice3/guides/troubleshooting/)
2. **Das ganze Display aufnehmen.** `pymobiledevice3 developer dvt screenshot nach-tap.png` erfasst den Hauptbildschirm. Mit passender Entwicklerdisk steht auch `developer core-device screen-capture screenshot nach-tap.png` zur Verfügung. Den Geräte-Screenshot nach der Öffnungsanimation mit dem Ausgangsbild vergleichen. So sieht der Agent die Systemtastatur, Safari-Leisten und verdeckte Bedienelemente im selben Bild. Falls das Gerät keinen automatisierten Tap bereitstellt, kann ein Mensch einmal tippen und der Agent dieselben Messungen und Bilder erfassen. [Geräte-Screenshots und Voraussetzungen](https://doronz88.github.io/pymobiledevice3/latest/guides/cli-recipes/)

## Woran der Agent einen Layoutfehler erkennt

Vor dem Tap, nach dem Öffnen und nach dem Schließen je einen Geräte-Screenshot und einen Messpunkt speichern. Geeignet sind `document.activeElement`, `innerHeight`, `document.documentElement.clientHeight`, `visualViewport.height`, `offsetTop`, `scale`, die Scrollposition und `getBoundingClientRect()` von Eingabefeld und Absende-Button. Dazwischen `visualViewport.resize` und `scroll` mit Zeitstempel erfassen. Safari kann die Höhe erst am Ende der Tastaturanimation aktualisieren. Für jeden Lauf die Gerätegröße, Ausrichtung, Position der Safari-Leiste und eine angeschlossene Hardwaretastatur festhalten. [WebKit zur Visual Viewport API](https://webkit.org/blog/9674/new-webkit-features-in-safari-13/) · [Zeitverhalten bei ausgeklappter Safari-Leiste](https://bugs.webkit.org/show_bug.cgi?id=265578) · [WebKit zur Hardwaretastatur](https://bugs.webkit.org/show_bug.cgi?id=190017)

Ein bestandener Test zeigt die erwartete Bildschirmtastatur **und** das für die Aufgabe benötigte Bedienelement, etwa den erreichbaren Absende-Button. Ein gesetzter Fokus oder eine Höhenänderung allein reicht als Beleg nicht aus. Auf dem iPad kann die schwebende Tastatur mitten im Fenster liegen. Wie Browser bei solchen nicht rechteckigen Überdeckungen ihren Viewport verändern, lässt die CSS-Spezifikation offen. Deshalb die angedockte und die schwebende iPad-Tastatur als getrennte Fälle prüfen. [Apple zur schwebenden iPad-Tastatur](https://support.apple.com/en-gb/guide/ipad/ipad02663f08/ipados) · [CSS Viewport zu schwebenden und geteilten Tastaturen](https://drafts.csswg.org/css-viewport-1/#interactive-widget-section)

Wenn ein unterstützter macOS-Testhost verfügbar ist, bietet **Appium XCUITest mit signiertem WebDriverAgent** einen weiteren Weg. Der Agent kann reguläres Safari im nativen Kontext bedienen und mit `mobile: isKeyboardShown` den Status der Systemtastatur zusätzlich zum Gerätebild prüfen. Appium dokumentiert dafür die Xcode-Anforderungen, den Entwicklermodus, das Pairing und die Signierung für reale Geräte. [Systemanforderungen](https://appium.github.io/appium-xcuitest-driver/latest/installation/requirements/) · [Einrichtung realer Geräte](https://github.com/appium/appium-xcuitest-driver/blob/master/docs/getting-started/device-setup.md) · [Tastaturstatus](https://appium.github.io/appium-xcuitest-driver/latest/reference/execute-methods/#mobile-iskeyboardshown)
