# taxsoma Scanner (Android)

Belege mit der Kamera fotografieren → ein A4-PDF (Zuschnitt und Entzerrung, Scan-Look,
Texterkennung Deutsch auf dem Handy) → an den Nutzer selbst:

- **Standard: per E-Mail.** Die App übergibt das PDF der Mail-App des Handys, adressiert an die
  eigene Adresse (einmal eingeben, bleibt nur auf dem Handy). Am PC den Anhang speichern und in
  taxsoma unter „Belege vom Handy“ mit „PDF übernehmen“ ablegen.
- **Optional: direkt per WLAN.** In taxsoma „Handy koppeln“, den QR-Code mit der Kamera-App
  öffnen (Link `taxsoma-scan:…`) oder den Kopplungstext in der App unter ⚙ einfügen. Danach geht
  „An PC (WLAN)“ per HTTPS an das geöffnete taxsoma-Fenster; die App vertraut nur dem
  Zertifikat aus dem QR-Code (Fingerabdruck), der Token weist das Handy aus.

Kein Server von taxsoma ist beteiligt, keine Google-Dienste nötig (läuft auch auf GrapheneOS).
Android 13+ (arm64).

## Bauen (kein Play-Store-Vertrieb, kein fertiges APK)

```sh
scanner/build.sh            # lädt Tesseract4Android 4.9.0 + deu.traineddata (SHA-256 geprüft)
adb install -r scanner/dist/taxsoma-scanner-*.apk
```

Braucht das Android-SDK (build-tools 36.1.0, platform android-36) und ein JDK, kein Gradle.
Ohne `KEYSTORE`/`KS_PASS` wird mit dem Debug-Schlüssel signiert.

Lizenzen: taxsoma MIT; Tesseract4Android und tessdata_fast Apache-2.0.
