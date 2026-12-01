# TeddyCloud Audio-Streaming-Erweiterung

## Architektur, MQTT-Integration und Latenzoptimierung

**Stand:** 29. November 2026\
**Ziel:** Technische Gesamtdokumentation der bisher erarbeiteten
Architektur und Erkenntnisse.

------------------------------------------------------------------------

## 1. Zielsetzung

Die Erweiterung soll Audio von verschiedenen Quellen über TeddyCloud auf
Tonieboxen wiedergeben:

-   Music Assistant als zentrale Musikverwaltung mit Queue, Playlist
    sowie Next/Previous.
-   AirPlay-Sender wie iPhone oder Mac über Shairport Sync.
-   Perspektivisch weitere Streamingquellen.
-   Pro aufgelegter Tonie-Figur ein eigener Player bzw. Audiostream.
-   Möglichst geringe zusätzliche Latenz.
-   Sendspin soll als Music-Assistant-native Möglichkeit für
    synchronisierte Multiroom-Wiedergabe evaluiert werden.

TeddyCloud bleibt für Figurenerkennung, Toniebox-Zuordnung und die
eigentliche Auslieferung an die Toniebox zuständig. Die Musiklogik und
Quellenintegration liegen überwiegend in Sidecar-Diensten.

## 2. Festgelegte Architekturentscheidungen

### 2.1 Ein Player pro Figur

Entscheidung: **`perfigure`**.

Jede Figur erhält einen eigenen logischen Player und einen eigenen
Audiozustand. Die RFID-UID der Figur dient als Schlüssel für die
Zuordnung. Die Toniebox wird über ihren Common Name (CN) aus dem
Zertifikat identifiziert.

Wichtig ist die Trennung von: - **Figur:** bestimmt den Inhalt bzw. den
logischen Player. - **Toniebox:** bestimmt das physische Wiedergabegerät
und den Verbindungs-/Auslieferungszustand.

### 2.2 Shairport Sync als AirPlay-Sidecar

Shairport Sync läuft als separater Docker-Sidecar. Für jede Figur bzw.
jeden konfigurierten Player wird eine eigene AirPlay-Instanz oder ein
sauber isolierter Player-Endpunkt benötigt.

Datenpfad:

`iPhone / Mac / AirPlay-Sender → Shairport Sync → Audio-Bridge → TeddyCloud`

AirPlay Classic bringt bereits protokollbedingt typischerweise eine
Latenz im Bereich von ungefähr 2 bis 2,25 Sekunden mit. AirPlay-2-Pfade
können je nach Sender, Empfänger und Build niedriger liegen; eine
universelle AirPlay-2-Unterstützung darf für die gewählte
Shairport-Sync-Konfiguration nicht vorausgesetzt werden. Für den ersten
stabilen Prototyp sollte AirPlay 1 als Ausgangspunkt dienen.

### 2.3 Sendspin für Music Assistant

Sendspin soll zusätzlich evaluiert werden, insbesondere als
Music-Assistant-native Multiroom-Verbindung.

Datenpfad:

`Music Assistant → Sendspin-Client im Sidecar → Audio-Bridge → TeddyCloud`

Sendspin ist mehr als ein WebSocket-PCM-Transport: Ein kompatibler
Client muss Zeitabgleich, Zeitstempel, Chunk-Verarbeitung und
Buffer-Management implementieren. Das Protokoll ist auf synchronisierte
Wiedergabe mehrerer Clients ausgelegt. Eine Synchronität der
nachgelagerten Tonieboxen ist dadurch aber nicht automatisch garantiert,
da deren Download- und Wiedergabepuffer separat arbeiten.

### 2.4 Audio-Bridge

Die Audio-Bridge ist die zentrale Übergabeschicht zwischen Quellen und
TeddyCloud.

Aufgaben: - PCM-Daten aus Shairport Sync und Sendspin entgegennehmen. -
Pro Figur/Player getrennte Streamzustände verwalten. - Audioformat
vereinheitlichen, sofern erforderlich. - Begrenzte Ringbuffer
verwenden. - Daten an TeddyClouds Webradio-/TAF-Encoder bzw. den dafür
vorgesehenen Stream-Provider übergeben. - Bei Live-Quellen veraltete
Rückstände kontrolliert verwerfen, statt unbegrenzt Latenz aufzubauen. -
Zeitstempel und Metriken für die Latenzanalyse erfassen.

Als internes Zielformat wurde **48 kHz, Stereo, signed 16-bit
little-endian (s16le)** vorgesehen, da TeddyClouds FFmpeg-Pfad ebenfalls
auf dieses PCM-Format ausgibt.

## 3. Gesamtübersicht der Datenflüsse

### AirPlay

`AirPlay-Sender → Shairport Sync (pro Figur) → PCM/FIFO oder lokaler IPC → Audio-Bridge → TeddyCloud → TAF/HTTP → Toniebox`

### Music Assistant / Sendspin

`Music Assistant → Sendspin → Sendspin-Client im Sidecar → Audio-Bridge → TeddyCloud → TAF/HTTP → Toniebox`

### Steuerung und Zuordnung

`Toniebox → TeddyCloud MQTT → Sidecar/Controller → Zuordnung RFID-UID ↔ Player ↔ Box`

Music Assistant verwaltet die Queue und die Transportsteuerung.
TeddyCloud ist nicht als vollständiger Musikplayer mit eigener Queue zu
behandeln.

## 4. TeddyCloud-MQTT-Integration

### 4.1 MQTT als zentrale Ereignisquelle

TeddyCloud MQTT soll die zentrale Quelle für folgende Informationen
sein: - Figur aufgelegt bzw. entfernt. - Toniebox-Zustand und
Playback-Status. - Lautstärke- und Gestenereignisse. - Zuordnung von
Figur und Box.

Der MQTT-Topic-Prefix ist konfigurierbar (Einstellung `mqtt.topic`). Der
Prefix `teddyCloud` darf daher nicht hart in den Sidecar eingebaut
werden.

### 4.2 Identifizierte Topics

Unter dem Standard-Prefix wurden im TeddyCloud-Repository unter anderem
diese Topics identifiziert:

``` text
teddyCloud/box/<BOX_CN>/TagValid
teddyCloud/box/<BOX_CN>/TagInvalid
teddyCloud/box/<BOX_CN>/Playback
teddyCloud/box/<BOX_CN>/ContentAudioId
teddyCloud/box/<BOX_CN>/ContentTitle
teddyCloud/box/<BOX_CN>/ContentPicture
```

Weitere identifizierte Event-Topics umfassen unter anderem:

``` text
VolumeLevel
VolumedB
Charger
VolUp
VolDown
KnockForward
KnockBackward
TiltForward
TiltBackward
```

Die vollständigen Topic-Pfade sollten anhand des konfigurierten Prefixes
und eines Live-Mitschnitts der tatsächlich eingesetzten Version
verifiziert werden.

### 4.3 TagValid-Payload

Die bisherige Quellcode-Recherche ergab: - Beim Auflegen wird die UID
der Figur als Payload veröffentlicht. - Beim Entfernen wird die UID mit
vorangestelltem Minuszeichen veröffentlicht, also sinngemäß `-<UID>`. -
Ungültige Tags werden über `TagInvalid` signalisiert.

Die relevanten TeddyCloud-Funktionen befinden sich in
`src/toniebox_state.c`, unter anderem `tbs_tag_placed()` und
`tbs_tag_removed()`.

Der Sidecar sollte: 1. Den Topic-Prefix konfigurierbar behandeln. 2. Die
Box anhand `<BOX_CN>` erkennen. 3. Die UID normalisieren und
Place/Remove unterscheiden. 4. Eine eindeutige Zuordnung zwischen UID,
Player und Box pflegen. 5. Doppelte oder verspätete Events idempotent
verarbeiten.

### 4.4 MQTT-Retain und Neustartverhalten

Die betrachteten Ereignisse sind nicht zuverlässig als retained State
verfügbar. Ein neu gestarteter Sidecar kann daher nicht davon ausgehen,
den aktuell aufgelegten Tag automatisch durch eine Retain-Nachricht zu
erhalten.

Daraus folgt: Es wird ein **Initial-State-Sync** benötigt. Mögliche
Ansätze: - TeddyCloud um einen expliziten State-Snapshot/API-Endpunkt
erweitern. - Eine geeignete Statusabfrage implementieren, sofern die
eingesetzte TeddyCloud-Version diese bereitstellt. - Den Zustand nach
Sidecar-Neustart durch erneutes Tag-Event bzw. kontrolliertes
Neuauflegen synchronisieren.

Nicht einfach annehmen, dass MQTT-Retain den aktuellen Zustand liefert.

### 4.5 Gesten als Steuerereignisse

Mögliche Zuordnung zu Music Assistant: - `KnockForward` → nächster
Titel. - `KnockBackward` → vorheriger Titel. - `TiltForward` /
`TiltBackward` → je nach gewünschter Bedienlogik Lautstärke oder andere
Aktionen. - `VolUp` / `VolDown` → Lautstärkeänderung.

Die Gesten müssen im Livebetrieb geprüft werden. Doppelbelegungen sind
zu vermeiden, insbesondere wenn die Toniebox selbst bereits
Lautstärkeänderungen ausführt.

### 4.6 Grenzen des MQTT-Steuerkanals

-   `Playback=ON` bedeutet nicht zwingend, dass bereits hörbarer Ton aus
    dem Lautsprecher kommt.
-   `CmdStop` stoppt die serverseitige Stream-Auslieferung, garantiert
    aber nicht, dass bereits heruntergeladene Daten auf der Toniebox
    sofort gestoppt werden.
-   Ein genereller Fernsteuerkanal für Pause/Resume/Next auf der
    Toniebox darf nicht vorausgesetzt werden.
-   Next/Previous sollte primär Music Assistant steuern, nicht durch
    eine vermeintliche TeddyCloud-Transportsteuerung simuliert werden.

## 5. Audio- und TAF-Pipeline

### 5.1 TeddyCloud-Webradio-Pfad

Die betrachtete TeddyCloud-Webradio-Pipeline nutzt FFmpeg, um Audio zu
dekodieren bzw. in PCM umzuwandeln, und anschließend den
TAF-/Opus-Encoding-Pfad.

In `src/toniefile.c` wurde insbesondere `toniefile_encode()` untersucht.
Der FFmpeg-Decoding-Pfad gibt PCM als `s16le`, 48 kHz, Stereo aus.

### 5.2 Feste TAF-Blockgröße

Die Quellcodeanalyse ergab: - `OPUS_FRAME_SIZE` entspricht 60-ms-Frames
bei 48 kHz. - `TONIEFILE_FRAME_SIZE` ist fest auf 4096 Byte gesetzt. -
Opus-Frames werden in Ogg-Seiten gepackt. - Ogg-Seiten werden an der
4096-Byte-Blockgrenze ausgegeben; der Block wird bei Bedarf aufgefüllt.

Damit werden Daten für die HTTP-Auslieferung nicht notwendigerweise nach
jedem 60-ms-Frame sichtbar, sondern in festen TAF-Blöcken.

Grobe zeitliche Entsprechung eines 4096-Byte-Blocks bei verschiedenen
Bitraten:

    Opus-Bitrate   Zeitäquivalent pro 4096 Byte
  -------------- ------------------------------
       96 kbit/s                     ca. 341 ms
      128 kbit/s                     ca. 256 ms
      160 kbit/s                     ca. 205 ms
      192 kbit/s                     ca. 171 ms

Das sind rechnerische Näherungen aus der Bitrate, keine gemessenen
Flush-Intervalle. Die tatsächliche Zeit bis zur Ausgabe hängt vom
Encoder und dem Füll-/Flush-Verhalten ab.

**Empfehlung:** zunächst 128 kbit/s testen. Höhere Bitraten können die
Audiozeit pro Block verringern, erhöhen aber den Datenbedarf. Die feste
TAF-Blockgröße sollte nicht verändert werden, solange die Kompatibilität
mit der Toniebox nicht nachgewiesen ist.

### 5.3 TeddyCloud-Version

Als relevante Basis wurde TeddyCloud v0.7.1 identifiziert. Die
Release-Hinweise nennen unter anderem Korrekturen bei der Auslieferung
von Stream-Dateien nach dem ersten EOF sowie bei der Blockausrichtung
mit sehr kleinen Opus-Paketen.

Für die Entwicklung sollte eine aktuelle, reproduzierbar festgelegte
TeddyCloud-Version verwendet werden. Vor dem Test ist zu prüfen, ob die
genannten Fixes in der konkret eingesetzten Version enthalten sind.

## 6. Latenz: Ursachen und Optimierung

### 6.1 Latenz entsteht an mehreren Stellen

Die Gesamtlatenz setzt sich aus mehreren Abschnitten zusammen:

1.  Sender-/Quellenpuffer, z. B. AirPlay.
2.  Shairport-Sync- bzw. Sendspin-Client-Puffer.
3.  IPC/FIFO und Audio-Bridge.
4.  PCM-Konvertierung und FFmpeg.
5.  Opus-Encoding und TAF-Blockbildung.
6.  HTTP-Auslieferung und Download durch die Toniebox.
7.  Interner Puffer und Wiedergabestart der Toniebox.
8.  WLAN- und Scheduling-Schwankungen.

Der Docker-Sidecar-Overhead ist bei lokaler IPC-/FIFO-Übergabe
normalerweise nicht der dominante Faktor. Entscheidend sind die
Protokollpuffer, die TAF-Blockbildung und die Toniebox-Wiedergabekette.

### 6.2 AirPlay-Puffer

Shairport Syncs Pipe-Backend kann einen gewünschten Puffer für die
Audioausgabe konfigurieren. In der dokumentierten Konfiguration wurde
ein Default von 44100 Frames genannt, was bei 44,1 kHz ungefähr einer
Sekunde entspricht.

Ein möglicher Testwert ist 4410 Frames, also ungefähr 100 ms bei 44,1
kHz. Das ist ein experimenteller Startwert und muss mit der konkret
verwendeten Shairport-Sync-Version und Konfiguration geprüft werden.

Wichtig: - AirPlay-Latenz ist nicht gleich FIFO-Latenz. - AirPlay
Classic bringt typischerweise bereits ungefähr 2 bis 2,25 Sekunden
Protokolllatenz mit. - Das Pipe-Backend führt nicht automatisch
Clock-Drift-Korrektur durch. - Der Leser muss kontinuierlich
konsumieren. - Ohne Clock-Korrektur kann es zu FIFO-Underflow oder
-Overflow kommen.

Für eine robuste Übergabe ist ein begrenzter Ringbuffer mit
Clock-Drift-Behandlung bzw. adaptivem Resampling sinnvoll.

### 6.3 Sendspin-Puffer

Sendspin verwendet Zeitstempel und Clock-Synchronisierung. Der Player
signalisiert unter anderem: - `min_buffer_ms` - `required_lead_time_ms`

Die Spezifikation sieht Audio-Chunks im Bereich von etwa 15 bis 150 ms
vor. Für erste LAN-Tests wurden folgende Werte als Ausgangspunkt
vorgeschlagen:

  Parameter                   Startwert
  ------------------------- -----------
  `min_buffer_ms`                 75 ms
  `required_lead_time_ms`        150 ms
  Chunk-Größe                 20--60 ms

Das sind Testwerte, keine universell optimalen Werte. Der Client muss
die Sendspin-Zeitbasis korrekt umsetzen. Bei Live-Quellen sollte nach
einem Stall ein alter Rückstand verworfen und am Live-Punkt
weitergespielt werden, statt die Latenz dauerhaft anwachsen zu lassen.

Diese Sendspin-Werte steuern ausschließlich den Sendspin-Client bzw.
dessen Übergabe an die Bridge. Sie reduzieren nicht direkt den Puffer
der Toniebox.

### 6.4 TeddyCloud-Webradio-Einstellungen

Für die untersuchte Webradio-Konfiguration wurden folgende Parameter
identifiziert:

-   `ffmpeg_sweep_startup_buffer` -- dokumentierter Standardwert `true`.
-   `ffmpeg_sweep_delay_ms` -- dokumentierter Standardwert 2000 ms.
-   `ffmpeg_stream_buffer_ms` -- dokumentierter Standardwert 2000 ms.

Für Live-Quellen als erste Experimente:

``` text
ffmpeg_sweep_startup_buffer=false
ffmpeg_stream_buffer_ms=750
```

Wenn der Startup-Sweep deaktiviert ist, ist `ffmpeg_sweep_delay_ms` für
diesen Pfad praktisch nicht mehr relevant.

750 ms ist ein vorsichtiger Startwert, kein garantiert optimaler Wert.
Danach schrittweise reduzieren und Stabilität sowie tatsächliche Latenz
messen. Ein zu kleiner Puffer kann Aussetzer oder unvollständige
Datenversorgung verursachen.

### 6.5 Audio-Bridge-Puffer

Empfehlung: - Ringbuffer pro Player/Quelle getrennt. - Harte Obergrenze
statt unbegrenzter Queue. - Als erster Versuch maximal ungefähr 100
ms. - Überläufe und Unterläufe messen und protokollieren. - Bei
Live-Quellen alte Chunks kontrolliert verwerfen. - Bei normaler
Musik-/Playlist-Wiedergabe nicht unbemerkt Audio verlieren; dort
Backpressure oder kontrolliertes Stoppen/Neustarten verwenden.

Chunks nur an sicheren Frame-/Paketgrenzen verwerfen. Ein beliebiges
Abschneiden von PCM kann Knackser verursachen; ein unkoordiniertes
Verwerfen von Opus-/Ogg-Daten kann die Dekodierung beschädigen.

## 7. Empfohlene erste Testkonfiguration

Die folgende Konfiguration ist ein Startpunkt für Messungen, keine
finale Optimierung:

  -----------------------------------------------------------------------
  Komponente                          Startwert / Einstellung
  ----------------------------------- -----------------------------------
  PCM-Zielformat                      48 kHz, Stereo, s16le

  Shairport Pipe-Puffer               ca. 100 ms (z. B. 4410 Frames bei
                                      44,1 kHz), versionsabhängig prüfen

  Sendspin `min_buffer_ms`            75 ms

  Sendspin `required_lead_time_ms`    150 ms

  Sendspin Chunk-Größe                20--60 ms

  Audio-Bridge Ringbuffer             max. ca. 100 ms

  TeddyCloud                          `false`
  `ffmpeg_sweep_startup_buffer`       

  TeddyCloud                          750 ms
  `ffmpeg_stream_buffer_ms`           

  Opus-Bitrate                        128 kbit/s

  TAF-Blockgröße                      unverändert 4096 Byte
  -----------------------------------------------------------------------

Die Parameter einzeln verändern. Sonst lässt sich nicht erkennen, welche
Änderung die Latenz oder Stabilität beeinflusst hat.

## 8. Mess- und Diagnosekonzept

### 8.1 Zeitpunkte instrumentieren

Für jeden Stream sollten Zeitstempel mindestens an diesen Stellen
erfasst werden:

  Marker   Ereignis
  -------- ----------------------------------------------------------
  t0       Audio-Chunk von AirPlay/Sendspin empfangen
  t1       Chunk in der Audio-Bridge angekommen
  t2       PCM-Konvertierung/FFmpeg abgeschlossen bzw. Daten bereit
  t3       TAF-Block vollständig
  t4       HTTP-Daten an die Toniebox gesendet
  t5       Erster hörbarer Ton an der Toniebox (extern gemessen)

Aus diesen Messpunkten lassen sich die Verzögerungen der einzelnen
Stufen ableiten. `Playback=ON` ist kein Ersatz für t5.

### 8.2 Externe Messung

Die tatsächliche akustische Latenz sollte mit einem externen Mikrofon
oder einer Audioaufnahme gemessen werden. Ein reproduzierbarer Testton
oder Impuls am Eingang erleichtert die Auswertung.

Für AirPlay muss die Latenz ab dem Zeitpunkt gemessen werden, an dem der
Sender den Ton tatsächlich an den AirPlay-Empfänger übergibt. Die
Anzeige „Wiedergabe läuft" reicht als Referenz nicht aus.

### 8.3 Zu protokollierende Metriken

-   Empfangszeitstempel und Chunk-Länge.
-   Queue-/Ringbuffer-Füllstand.
-   Anzahl verworfener Chunks.
-   FIFO-Underflows und -Overflows.
-   FFmpeg- und Encoder-Laufzeiten.
-   Zeit bis zum vollständigen TAF-Block.
-   HTTP-Sendezeitpunkte und Durchsatz.
-   MQTT-Tag- und Playback-Events.
-   Zeit vom Tag-Auflegen bis zur Stream-Zuordnung.
-   Zeit vom Startsignal bis zum ersten hörbaren Ton.

## 9. Multiroom und Synchronität

Sendspin kann die Synchronisierung zwischen kompatiblen Sendspin-Playern
über Clock-Sync und Zeitstempel koordinieren. Die Audio-Bridge sollte
diese Zeitinformationen nicht unnötig verwerfen.

Allerdings ist die Toniebox downstream ein eigenständiger
Wiedergabepfad: - Downloadverhalten und interne Pufferung sind nicht
vollständig durch Sendspin kontrolliert. - TeddyCloud liefert TAF-Blöcke
über HTTP aus. - Die Toniebox kann Daten vorab herunterladen. - Der
tatsächliche akustische Start kann von Box zu Box variieren.

Daher ist zunächst zwischen zwei Zielen zu unterscheiden: 1.
**Synchroner Quell-/Sidecar-Eingang:** Sendspin-Clients erhalten
zeitlich abgestimmte Daten. 2. **Synchroner
Toniebox-Lautsprecherausgang:** muss separat empirisch nachgewiesen
werden.

Eine framegenaue Multiroom-Synchronität der Tonieboxen darf nicht
versprochen werden, bevor sie gemessen wurde.

## 10. Offene Punkte und Risiken

1.  **MQTT-Live-Mitschnitt:** Payloads und vollständige Topic-Pfade mit
    der konkreten TeddyCloud-Konfiguration verifizieren.
2.  **Initial-State-Sync:** belastbare Lösung für Sidecar-Neustarts ohne
    retained Tag-State definieren.
3.  **Pro-Figur-AirPlay:** prüfen, wie mehrere Shairport-Sync-Instanzen
    sauber benannt, isoliert und dynamisch verwaltet werden.
4.  **Shairport-Version:** Pipe-Backend-Optionen und tatsächliche
    Pufferwirkung für die gewählte Version verifizieren.
5.  **AirPlay 2:** nicht als Voraussetzung einplanen, solange die
    konkrete Build-/Senderkombination nicht getestet ist.
6.  **Sendspin-Client:** Clock-Sync, Zeitstempel, Buffer-Reporting und
    Stall-Recovery vollständig implementieren bzw. einen geeigneten
    Client integrieren.
7.  **TeddyCloud-Live-Eingang:** prüfen, welche
    Webradio-/Content-Konfiguration in der konkreten Version tatsächlich
    unterstützt wird. Keine nicht verifizierten Felder wie `live: true`
    als allgemeine Lösung voraussetzen.
8.  **TAF-Blockbildung:** tatsächliche Flush-Intervalle messen; die
    Bitratenrechnung ist nur eine Näherung.
9.  **Toniebox-Latenz:** Download- und Wiedergabepuffer empirisch
    bestimmen.
10. **Gesten:** Eventsemantik und mögliche Kollisionen mit der nativen
    Toniebox-Bedienung prüfen.
11. **Fehlerbehandlung:** WLAN-Aussetzer, Box-Wechsel, Tag-Wechsel
    während laufender Wiedergabe und Sidecar-Neustarts testen.
12. **Queue-Verhalten:** sicherstellen, dass Next/Previous immer den
    richtigen Music-Assistant-Player bzw. die richtige Figur adressiert.

## 11. Empfohlene Implementierungsreihenfolge

### Phase 1 -- TeddyCloud-Anbindung

-   MQTT-Client mit konfigurierbarem Topic-Prefix.
-   TagValid/TagInvalid parsen.
-   RFID-UID und Box-CN sauber zuordnen.
-   State-Snapshot-/Resync-Konzept implementieren.
-   Ereignisse und Zustandswechsel protokollieren.

### Phase 2 -- Audio-Bridge und TeddyCloud-Ausgabe

-   PCM-Eingang und internes Zielformat definieren.
-   Pro Figur getrennte Stream-Instanz.
-   Begrenzten Ringbuffer implementieren.
-   TeddyCloud-Webradio-/TAF-Pfad anbinden.
-   Erst einen einzelnen Teststream stabil zum Laufen bringen.

### Phase 3 -- AirPlay

-   Eine Shairport-Sync-Instanz anbinden.
-   Pipe/FIFO oder lokale IPC-Übergabe testen.
-   Puffer und Clock-Drift messen.
-   Danach Instanzen pro Figur verwalten.

### Phase 4 -- Music Assistant / Sendspin

-   Sendspin-Client oder geeignete Implementierung integrieren.
-   Clock-Sync und Zeitstempel durch die Bridge erhalten.
-   Queue-Steuerung und Next/Previous an Music Assistant anbinden.
-   MQTT-Gesten als optionale Steuerung ergänzen.

### Phase 5 -- Latenz und Multiroom

-   Zeitmarker t0 bis t5 erfassen.
-   Jeweils nur einen Pufferparameter ändern.
-   AirPlay und Sendspin getrennt messen.
-   Multiroom-Abweichungen zwischen mehreren Tonieboxen erfassen.
-   Stabilität vor aggressiver Latenzreduktion priorisieren.

## 12. Quellen und geprüfte Repository-Stellen

### TeddyCloud-Repository

Repository: https://github.com/toniebox-reverse-engineering/teddycloud

Untersuchte Dateien: - `src/toniebox_state.c` -- Tag-Events und
Toniebox-Zustand. - `src/handler_rtnl.c` --
Netzwerk-/Verbindungsbehandlung im untersuchten Pfad. - `src/mqtt.c` --
MQTT-Veröffentlichung und Topic-Verhalten. - `src/toniefile.c` --
TAF-/Opus-Encoding, Blockbildung und FFmpeg-Audio-Decoding. -
`docs/webradio-streaming.md` -- Webradio-Streaming und
Tuning-Einstellungen.

Release-Hinweise: - TeddyCloud v0.7.1:
https://github.com/toniebox-reverse-engineering/teddycloud/releases

### Sendspin

-   Spezifikation: https://github.com/Sendspin/spec
-   Spezifikationsdokumentation:
    https://www.sendspin-audio.com/build/spec/
-   Entwicklerleitfaden: https://www.sendspin-audio.com/build/guide/all/

### Shairport Sync

-   Repository und Dokumentation:
    https://github.com/mikebrady/shairport-sync
-   Pipe-Backend und Audio-Backend-Optionen sind versionsabhängig; die
    konkrete Konfiguration anhand der eingesetzten Version prüfen.

### Toniebox-Format-/Inhaltsreferenz

-   Toniebox-Hacking-Wiki, `content.json`:
    https://toniebox-reverse-engineering.github.io/

------------------------------------------------------------------------

## 13. Kurzfazit

Die sinnvollste Architektur ist eine schlanke, pro Figur isolierte
Audio-Bridge zwischen den Quell-Sidecars und TeddyCloud. MQTT liefert
die Figur-/Box-Ereignisse; Music Assistant verwaltet Musik und Queue;
Shairport Sync übernimmt AirPlay; Sendspin wird als MA-native
Multiroom-Option evaluiert.

Für niedrige Latenz sollte zuerst die zusätzliche Pufferung in Sidecars,
Bridge, FFmpeg und TeddyCloud begrenzt werden. Die festen
4096-Byte-TAF-Blöcke und die Toniebox-eigene
Download-/Wiedergabepufferung setzen jedoch Grenzen. Deshalb sind
Messpunkte bis zum ersten hörbaren Ton entscheidend. Die vorgeschlagenen
Pufferwerte sind Startwerte für kontrollierte Tests und keine
garantierten Optimalwerte.

---

# 14. Fork von TeddyCloud: erforderliche Änderungen und Vorgehensplan

Dieses Kapitel beschreibt, wie die Erweiterung als eigener TeddyCloud-Fork umgesetzt werden könnte. Ziel ist, die Änderungen so zu strukturieren, dass sie nachvollziehbar, testbar und möglichst gut gegenüber dem Upstream-Projekt wartbar bleiben.

## 14.1 Grundsatzentscheidung: möglichst wenig in den TeddyCloud-Kern verlagern

Die bevorzugte Architektur bleibt:

- TeddyCloud-Fork: stellt stabile Integrationspunkte, Konfiguration, Statusabfragen und gegebenenfalls einen dedizierten Audio-Input bereit.
- Audio-Sidecar: verwaltet Shairport Sync, Sendspin, PCM-Routing, Ringbuffer und Quellen.
- Music Assistant: verwaltet Musikbibliothek, Queue, Playlist und Transportsteuerung.
- MQTT: transportiert Box-/Figur-Ereignisse und Steuerereignisse.

Nicht empfehlenswert wäre, Shairport Sync, Sendspin oder die gesamte Music-Assistant-Logik direkt in TeddyCloud einzubauen. Das würde Abhängigkeiten, Build-Komplexität und Wartungsaufwand des TeddyCloud-Kerns deutlich erhöhen.

Der Fork sollte daher vor allem die Stellen erweitern, an denen TeddyCloud seine vorhandene Webradio-/TAF-Pipeline kontrolliert und an denen ein externer Dienst zuverlässig angebunden werden kann.

## 14.2 Vor dem Fork: Upstream-Basis festlegen

Vor dem ersten Commit:

1. Upstream-Repository forken: `toniebox-reverse-engineering/teddycloud`.
2. Einen klaren Upstream-Remote (`upstream`) und einen eigenen Fork-Remote (`origin`) konfigurieren.
3. Einen festen Ausgangsstand wählen, vorzugsweise einen aktuellen Release-Tag oder einen konkret getesteten Commit.
4. Den Fork zunächst unverändert bauen und ausführen.
5. Docker-Image, Konfiguration, Datenverzeichnisse und Updateprozess dokumentieren.
6. Einen reproduzierbaren Test mit einer realen Toniebox durchführen, bevor Änderungen vorgenommen werden.

Beispiel für die Remote-Struktur:

```bash
git clone https://github.com/<eigener-account>/teddycloud.git
cd teddycloud
git remote add upstream https://github.com/toniebox-reverse-engineering/teddycloud.git
git fetch upstream
git checkout -b feature/audio-bridge
```

Die Platzhalter `<eigener-account>` und der Branchname sind entsprechend anzupassen.

Empfohlene Branch-Strategie:
- `main`: stabiler Fork-Stand.
- `upstream-sync`: temporärer Branch zum Übernehmen von Upstream-Änderungen.
- `feature/audio-bridge`: Entwicklung der Audio-Integration.
- Weitere kleine Feature-Branches für MQTT-State-Sync, HTTP-Input, Konfiguration und Tests.

Upstream-Änderungen sollten regelmäßig in einem separaten Merge-/Rebase-Schritt übernommen werden. Große, unstrukturierte Änderungen direkt auf `main` erschweren spätere Updates.

## 14.3 Zielbild der Änderungen im Fork

Der Fork sollte idealerweise nur diese TeddyCloud-seitigen Fähigkeiten ergänzen:

1. Einen stabilen externen Live-Audio-Eingang oder eine klar definierte Übergabe an die vorhandene Webradio-Pipeline.
2. Eine eindeutige Zuordnung des Streams zu einer Toniebox und/oder Figur.
3. Eine Statusabfrage, mit der Sidecars nach Neustarts den aktuellen Box-/Tag-Zustand synchronisieren können.
4. Konfigurierbare MQTT-Topics bzw. dokumentierte Event-Semantik.
5. Kontrollierbare Pufferparameter für Live-Streaming.
6. Logs und Metriken zur Analyse der Stream-Latenz.

Die eigentliche AirPlay- und Sendspin-Protokollimplementierung sollte außerhalb des TeddyCloud-Prozesses bleiben.

## 14.4 Codebereiche im TeddyCloud-Fork untersuchen und ändern

Die folgenden Dateien wurden in der bisherigen Repository-Recherche als relevante Einstiegspunkte identifiziert. Vor der Implementierung müssen die Funktionssignaturen und Datenstrukturen im gewählten Upstream-Commit erneut geprüft werden, da sich der Code zwischen Versionen ändern kann.

| Datei | Aufgabe im Fork |
|---|---|
| `src/toniebox_state.c` | Tag auflegen/entfernen, Box-Zustand, State-Snapshot vorbereiten |
| `src/mqtt.c` | MQTT-Events, Topic-Prefix, Payloads und gegebenenfalls neue Statusmeldungen |
| `src/toniefile.c` | TAF-/Opus-Encoding, Blockbildung und Übergabe von PCM |
| `docs/webradio-streaming.md` | Live-Input, Pufferoptionen und Betriebsverhalten dokumentieren |
| `src/handler_rtnl.c` | Nur ändern, falls die konkrete Verbindungs-/Stream-Lifecycle-Logik dies erfordert |

Vor jedem Eingriff sollte mit Code-Suche nachvollzogen werden, wer die betreffende Funktion aufruft, welche Threads sie verwenden und wer Speicher bzw. Stream-Ressourcen besitzt. Keine Funktion nur anhand ihres Namens erweitern, ohne den gesamten Aufrufpfad zu prüfen.

### 14.4.1 Audio-Input von der vorhandenen Webradio-Pipeline entkoppeln

Zuerst sollte geprüft werden, ob die bestehende Webradio-Pipeline bereits einen geeigneten PCM-Eingang oder eine wiederverwendbare Stream-Abstraktion besitzt.

Wenn das möglich ist:
- Den neuen Eingang als weiteren Input-Typ an die bestehende Pipeline anschließen.
- Den vorhandenen FFmpeg-/TAF-Encoder weiterverwenden.
- Keine zweite, parallele TAF-Implementierung schreiben.
- Bestehendes Webradio-Verhalten unverändert lassen.

Wenn kein geeigneter Input-Hook existiert, sollte eine kleine, klar abgegrenzte Input-Abstraktion ergänzt werden. Denkbare interne Operationen sind:
- Input öffnen und schließen.
- PCM-Daten lesen oder entgegennehmen.
- EOF bzw. temporären Datenmangel unterscheiden.
- Fehlerzustand melden.
- Stream stoppen und Ressourcen freigeben.

Die konkrete API sollte sich an TeddyClouds vorhandenen C-Konventionen orientieren. Keine dieser beispielhaften Operationen ist als bereits existierende TeddyCloud-Funktion zu verstehen.

### 14.4.2 Externen PCM-Eingang definieren

Für den Fork ist ein lokaler, abgesicherter Eingang sinnvoll, den die Audio-Bridge beschicken kann.

Mögliche Varianten:

**Variante A – FIFO/Named Pipe**
- Einfacher Datenpfad und geringer Overhead.
- Gut für einen lokalen Sidecar im selben Host bzw. über ein gemeinsames Volume.
- Benötigt klares Verhalten bei Writer-Neustart, EOF und mehreren Lesern.
- Eine FIFO ist ein Byte-Stream und transportiert selbst keine Metadaten wie Figur-ID oder Zeitstempel.

**Variante B – lokaler HTTP-Streaming-Endpunkt**
- Kann Player-ID, Stream-ID und Audioformat über Header oder URL-Parameter transportieren.
- Einfacher über Containergrenzen hinweg zu nutzen.
- Benötigt Backpressure, Verbindungsabbruchbehandlung und Authentifizierung.
- Der Endpunkt darf nicht ungeschützt im LAN oder Internet erreichbar sein.

**Variante C – Unix Domain Socket**
- Lokale IPC mit klarer Verbindungssemantik.
- Kann Metadaten und PCM-Daten getrennt transportieren.
- Docker-Mounts und Berechtigungen müssen sauber konfiguriert werden.

Empfehlung: Für einen ersten lokalen Prototyp FIFO oder Unix Domain Socket testen. Wenn die Bridge unabhängig deploybar sein und mehrere Player dynamisch verwalten soll, ist ein klar spezifizierter lokaler HTTP- oder Socket-Endpunkt oft flexibler.

Unabhängig von der Transportart muss das Protokoll festlegen:
- Sample-Format und Endianness.
- Sample-Rate und Kanalzahl.
- Chunk-Größe bzw. Framing.
- Player-/Figur-ID.
- Stream-ID und Generation/Epoch.
- Start, Stop, EOF und Fehler.
- Verhalten bei Überlast und Rückstau.

### 14.4.3 Stream-Lifecycle pro Figur

Der Fork muss einen Stream eindeutig einer Figur und einer Box zuordnen können.

Zu implementierende Zustandsübergänge:
1. MQTT meldet eine gültige Figur als aufgelegt.
2. TeddyCloud aktualisiert seinen Box-/Tag-Zustand.
3. Die Integration ordnet die UID einem Player zu.
4. Der Sidecar startet bzw. aktiviert den passenden Audio-Input.
5. Ein neuer Stream erhält eine eindeutige Stream-ID oder Generation.
6. Bei Tag-Entfernung wird der zugehörige Stream kontrolliert beendet oder entkoppelt.
7. Bei einem neuen Tag wird kein alter Buffer-Inhalt weitergespielt.

Wichtige Schutzmaßnahmen:
- Ein verspäteter Chunk eines alten Streams darf nicht in den neuen Stream gelangen.
- Zwei Boxen dürfen nicht versehentlich denselben Ringbuffer teilen.
- Mehrere Tonieboxen mit derselben Figur müssen gemäß einer expliziten Policy behandelt werden.
- Ein Tag-Wechsel während laufender Wiedergabe muss atomar bzw. mit klarer Reihenfolge behandelt werden.

Es sollte eine explizite Policy geben, was bei derselben Figur auf mehreren Boxen passiert: unabhängige Streams, gemeinsamer Music-Assistant-Player oder nur eine aktive Box. Diese Entscheidung ist noch offen.

## 14.5 MQTT im Fork verbessern

### 14.5.1 Topic-Prefix und Event-Schema

Der konfigurierbare MQTT-Prefix muss an einer zentralen Stelle verwendet werden. Keine neuen Topics mit fest verdrahtetem `teddyCloud`-Prefix erzeugen.

Für neue Events sollte ein konsistentes Schema dokumentiert werden:
- Topic-Pfad.
- Payload-Format.
- QoS.
- Retain-Verhalten.
- Zeitpunkt der Veröffentlichung.
- Bedeutung bei Place, Remove, Reconnect und Fehler.

Bestehende Topics sollten nicht ohne Not umbenannt oder semantisch verändert werden, damit bestehende Integrationen kompatibel bleiben.

### 14.5.2 State-Snapshot ergänzen

Ein besonders wertvoller Fork-Beitrag wäre eine Möglichkeit, den aktuellen Zustand nach einem MQTT-Reconnect oder Sidecar-Neustart abzurufen.

Mögliche Umsetzung:
- Ein dedizierter Status-Endpunkt, der pro Box mindestens Common Name, aktuelle Tag-UID und relevante Playback-/Stream-Informationen ausgibt.
- Alternativ ein MQTT-State-Topic, das den vollständigen aktuellen Zustand retained veröffentlicht und bei jeder Änderung aktualisiert wird.
- Noch besser: Snapshot plus Event-Stream, damit ein Client einen konsistenten Ausgangszustand laden und danach Events abonnieren kann.

Bei Snapshot plus Event-Stream muss ein Race zwischen Snapshot-Abfrage und Event-Abonnement vermieden werden. Dafür sollte eine Sequenznummer, ein Zeitstempel oder ein anderer konsistenter Synchronisationsmechanismus vorgesehen werden.

Sicherheitsaspekte:
- Statusendpunkt nur im internen Netz bzw. mit Authentifizierung anbieten.
- Keine sensiblen Zertifikats- oder Schlüsselmaterialien veröffentlichen.
- Eingaben und Box-IDs validieren.

### 14.5.3 MQTT-Events nicht als alleinige Wahrheit für Audio-Start behandeln

`Playback=ON` darf nicht als Bestätigung des ersten hörbaren Tons interpretiert werden. Der Fork sollte Zustände sauber unterscheiden, beispielsweise:
- Tag erkannt.
- Stream zugeordnet.
- Stream bereit.
- Daten werden ausgeliefert.
- Toniebox meldet Playback.
- Akustischer Start (nur extern messbar, nicht direkt durch MQTT garantiert).

Diese Trennung verhindert falsche Statusanzeigen und erleichtert die Fehlersuche.

## 14.6 Konfiguration im Fork

Neue Optionen sollten in TeddyClouds bestehendes Konfigurationssystem integriert werden. Keine zweite, konkurrierende Konfigurationsdatei einführen, wenn die vorhandene Konfigurationsstruktur erweitert werden kann.

Mögliche neue Konfigurationsgruppen – Namen sind Vorschläge und müssen an die bestehenden Namenskonventionen angepasst werden:

```ini
[audio_input]
enabled = false
type = unix_socket
socket_path = /run/teddycloud/audio.sock
sample_rate = 48000
channels = 2
format = s16le
max_buffer_ms = 100

[audio_input_security]
require_local_access = true

[audio_stream]
live_mode = true
opus_bitrate = 128000
ffmpeg_sweep_startup_buffer = false
ffmpeg_stream_buffer_ms = 750
```

Die tatsächlichen Schlüssel, Syntax und Standardwerte müssen mit TeddyClouds Konfigurationsparser abgeglichen werden. Das Beispiel ist ein Entwurf, keine bereits implementierte Konfiguration.

Prinzipien:
- Neue Funktion standardmäßig deaktiviert, damit bestehende Installationen unverändert bleiben.
- Sinnvolle Validierung und Fehler bei ungültigen Werten.
- Puffergrenzen erzwingen.
- Änderungen an bestehenden Webradio-Defaults vermeiden.
- Konfigurationsbeispiele und Upgrade-Hinweise mitliefern.

## 14.7 Threading, Speicher und Fehlerbehandlung

Audio-Code ist besonders empfindlich gegenüber Blockaden und unkontrolliertem Speicherwachstum.

Im Fork sicherstellen:
- Kein Netzwerkzugriff im MQTT-Callback, der lange blockieren kann.
- Keine Encoder-Arbeit in einem MQTT-Event-Callback.
- Klare Thread-Zuständigkeiten und definierte Übergabequeues.
- Begrenzte Speicherpuffer pro Player.
- Saubere Behandlung von EOF, Disconnect, Timeout und Reconnect.
- Keine Verwendung freigegebener Buffer nach Stop oder Tag-Wechsel.
- Stream-Abbruch muss blockierte Reader/Writer zuverlässig aufwecken.
- Bei Überlast definierte Strategie: Backpressure, kontrollierter Drop oder Stream-Neustart.
- Alle Ressourcen beim Herunterfahren freigeben.

Wenn die bestehende TeddyCloud-Architektur bereits einen Event-Loop oder Thread-Pool nutzt, sollte die Erweiterung diesen Mechanismus verwenden, statt ein paralleles, unkoordiniertes Thread-Modell einzuführen.

## 14.8 HTTP-/Webradio-Verhalten und Live-Edge

Der Fork muss klären, wie die Toniebox den Stream abruft und wie TeddyCloud mit EOF, erneutem Abruf und bereits ausgelieferten Daten umgeht.

Zu prüfen und zu testen:
- Bleibt ein Stream-Endpunkt über den ersten EOF hinaus gültig, wenn Live-Daten weiter eintreffen?
- Wie wird ein Reader behandelt, der kurzzeitig keine Daten erhält?
- Kann ein Client nach Verbindungsabbruch an einer definierten Position fortsetzen?
- Werden alte Daten erneut ausgeliefert oder kann ein Live-Edge hergestellt werden?
- Was passiert, wenn der Tag gewechselt wird, während ein HTTP-Request aktiv ist?
- Wie wird verhindert, dass Daten aus einer vorherigen Stream-Generation ausgeliefert werden?

Eine echte Live-Edge-Funktion sollte explizit implementiert und getestet werden. Nicht davon ausgehen, dass eine beliebige `live`- oder `nocloud`-Option automatisch das gewünschte Verhalten erzeugt.

## 14.9 API- und Statusmodell für den Sidecar

Auch wenn MQTT der primäre Eventkanal bleibt, ist eine kleine lokale Statusschnittstelle sinnvoll.

Denkbare Informationen pro Box:
- Box-CN.
- Aktuelle Tag-UID.
- Zugeordnete Player-ID.
- Stream-ID/Generation.
- Streamzustand.
- Audioformat.
- Ringbuffer-Füllstand.
- Letzter Datenempfang.
- Letzter Fehler.
- Zeitpunkt des letzten Tag-Events.

Ein mögliches konzeptionelles Statusobjekt:

```json
{
  "box": "BOX_COMMON_NAME",
  "tag_uid": "0123456789ABCDEF",
  "player_id": "figure-0123456789ABCDEF",
  "stream_id": "generation-42",
  "state": "streaming",
  "audio": {
    "sample_rate": 48000,
    "channels": 2,
    "format": "s16le"
  },
  "buffer_ms": 84
}
```

Das ist ein Schema-Beispiel und keine bereits vorhandene TeddyCloud-API. Tatsächliche Feldnamen und Authentifizierung sind bei der Implementierung festzulegen.

## 14.10 Tests, die der Fork zwingend bestehen sollte

### Funktionale Tests
- Tag auflegen und UID korrekt erkennen.
- Tag entfernen und nur den zugehörigen Stream stoppen.
- Ungültigen Tag behandeln.
- Zwei Boxen mit unterschiedlichen Figuren parallel betreiben.
- Schnellen Tag-Wechsel ohne Audio-Leckage zwischen Streams.
- Sidecar-Neustart und anschließender State-Sync.
- TeddyCloud-Neustart bei laufendem Sidecar.
- MQTT-Broker-Neustart.
- Quelle stoppen und neu starten.

### Audio-Tests
- PCM-Format und Kanalreihenfolge prüfen.
- Keine unbeschränkte Pufferzunahme bei langsamer Toniebox.
- FIFO-/Socket-Disconnect sauber behandeln.
- Underflow und Overflow gezielt simulieren.
- Lange Wiedergabe auf Speicherwachstum prüfen.
- Stream-Wechsel ohne alte Restdaten.
- TAF-Blockgrenzen und Ogg-/Opus-Decodierbarkeit prüfen.

### Kompatibilitätstests
- Vorhandenes Webradio funktioniert unverändert.
- Lokale und Cloud-/Datei-basierte Inhalte funktionieren wie vor dem Fork.
- Standardkonfiguration ohne Audio-Bridge bleibt kompatibel.
- Update einer bestehenden Installation erhält Konfiguration und Daten.
- Docker-Neustart und Container-Recreation funktionieren.

### Performance- und Latenztests
- t0 bis t5 aus Kapitel 8 messen.
- CPU- und RAM-Verbrauch bei mehreren Figuren erfassen.
- Verhalten bei WLAN-Jitter und Paketverlust prüfen.
- Mehrere parallele Streams über längere Zeit testen.
- Pufferwerte einzeln variieren und Messergebnisse vergleichen.

## 14.11 Build, Docker und Deployment

Bei einem Fork müssen nicht nur die C-Quellen, sondern auch Build- und Deployment-Artefakte angepasst werden.

Zu prüfen:
- Dockerfile und Build-Kontext.
- Abhängigkeiten für FFmpeg/Opus und gegebenenfalls neue IPC-Bibliotheken.
- Architekturübergreifende Builds (z. B. amd64/arm64, soweit vom Projekt unterstützt).
- Image-Tags und Versionskennzeichnung des Forks.
- Volumes und Socket-Berechtigungen.
- Container-Netzwerk und MQTT-Erreichbarkeit.
- Healthchecks und Startreihenfolge.
- Logs auf stdout/stderr, damit Docker-Logs nutzbar bleiben.
- Upgrade- und Rollback-Verfahren.

Shairport Sync und der Sendspin-Client sollten zunächst eigenständige Services bleiben. Der Compose-Stack kann sie gemeinsam mit TeddyCloud starten, aber die Komponenten sollten getrennte Prozesse und klar definierte Schnittstellen behalten.

Beispielhafte Service-Aufteilung:

```text
docker-compose
├── teddycloud-fork
├── audio-bridge
├── shairport-sync-figure-a
├── shairport-sync-figure-b
└── sendspin-client
```

Das ist ein logisches Zielbild. Ob pro Figur ein eigener Shairport-Container oder eine dynamische Instanzverwaltung in einem Container besser ist, sollte anhand der benötigten AirPlay-Anzeigenamen, Isolation und Ressourcen entschieden werden.

## 14.12 Dokumentation und Upstream-Fähigkeit

Um den Fork langfristig wartbar zu halten:
- Jede neue Konfigurationsoption dokumentieren.
- MQTT-Topic- und Payload-Schema dokumentieren.
- Audio-Input-Protokoll spezifizieren.
- Architekturentscheidungen in kurzen ADRs (Architecture Decision Records) festhalten.
- Neue Funktionen mit Tests absichern.
- Änderungen an bestehenden Webradio-Funktionen vermeiden, sofern nicht erforderlich.
- Commits klein und thematisch getrennt halten.
- Upstream-Kompatibilität regelmäßig prüfen.
- Generische Verbesserungen – etwa ein allgemeiner PCM-Input oder State-Snapshot – nach Möglichkeit als Pull Request an Upstream anbieten.

Ein guter Fork verändert TeddyCloud nicht unnötig zu einem Music-Assistant- oder AirPlay-Server. Er ergänzt eine saubere Schnittstelle, über die externe Audio- und Steuerdienste angebunden werden können.

## 14.13 Konkrete To-do-Liste für die Fork-Umsetzung

### Schritt 1 – Basis reproduzieren
- [ ] Upstream-Commit/Release festlegen.
- [ ] Fork erstellen und Remotes konfigurieren.
- [ ] Unveränderten Build durchführen.
- [ ] Unverändertes Docker-Deployment testen.
- [ ] Webradio mit einer Toniebox als Baseline testen.
- [ ] Aktuelle Konfiguration und Testdaten sichern.

### Schritt 2 – Codepfade verstehen
- [ ] Aufrufpfad von Webradio bis TAF-Ausgabe vollständig nachverfolgen.
- [ ] Threading und Ownership der Audio-Buffer dokumentieren.
- [ ] MQTT-Publish- und Subscribe-Verhalten nachvollziehen.
- [ ] Tag-Lifecycle und Box-CN-Zuordnung dokumentieren.
- [ ] EOF-/Reconnect-Verhalten des HTTP-Streams messen.

### Schritt 3 – Kleine TeddyCloud-Erweiterungen
- [ ] State-Snapshot bzw. retained State mit konsistenter Semantik ergänzen.
- [ ] Externen Audio-Input als separaten Input-Typ entwerfen.
- [ ] Player-/Stream-ID und Generation einführen.
- [ ] Konfiguration mit deaktiviertem Default ergänzen.
- [ ] Logging und Statusmetriken ergänzen.

### Schritt 4 – Audio-Bridge anbinden
- [ ] IPC-Protokoll festlegen.
- [ ] PCM-Format und Chunk-Framing implementieren.
- [ ] Begrenzte Puffer und Backpressure definieren.
- [ ] Stream-Start/Stop und Tag-Wechsel testen.
- [ ] Einen einzelnen Audio-Teststream über die Toniebox ausgeben.

### Schritt 5 – Quellen integrieren
- [ ] Shairport Sync zunächst mit einer Instanz anbinden.
- [ ] AirPlay-Puffer und Driftverhalten messen.
- [ ] Mehrere Figuren/Player isolieren.
- [ ] Sendspin-Client integrieren.
- [ ] Music-Assistant-Queue und Next/Previous zuordnen.

### Schritt 6 – Stabilität und Release
- [ ] Testmatrix aus Kapitel 14.10 abarbeiten.
- [ ] Latenz t0–t5 dokumentieren.
- [ ] Langzeittest mit mehreren Boxen durchführen.
- [ ] Docker-Images versionieren.
- [ ] Migrations- und Rollback-Anleitung schreiben.
- [ ] Fork-Änderungen in getrennte, reviewbare Commits aufteilen.

## 14.14 Empfohlene Reihenfolge der eigentlichen Codeänderungen

Für das erste lauffähige Ergebnis sollte der Fork nicht alle Features gleichzeitig implementieren. Die Reihenfolge mit dem geringsten Risiko ist:

1. **State-Sync:** aktuelle Figur pro Box zuverlässig abrufbar machen.
2. **Externer PCM-Input:** einen einzelnen PCM-Stream in den bestehenden TeddyCloud-Encoding-Pfad einspeisen.
3. **Stream-Lifecycle:** Start/Stop, Tag-Wechsel und Stream-Generation robust machen.
4. **Latenzmessung:** Marker bis zur HTTP-Auslieferung integrieren und akustische Messung ergänzen.
5. **AirPlay:** Shairport Sync als erste reale Quelle anschließen.
6. **Sendspin:** danach Sendspin-Zeitstempel und Clock-Sync ergänzen.
7. **Multiroom:** erst nach stabilen Einzelstreams Synchronität zwischen mehreren Tonieboxen messen.

Damit wird zuerst die TeddyCloud-seitige Integrationsfähigkeit geschaffen. Die verschiedenen Quellprotokolle können danach unabhängig voneinander entwickelt und getestet werden.
