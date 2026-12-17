# Demo-Skript und Ablaufplan (15 Minuten)

Prüfungsleistung §6: 15 Minuten allein mit dem Prüfer, Überblick und Demonstration der Ergebnisse. Die Folien (11, mit Titel- und Schlussfolie, die Demo hat keine eigene Folie) stehen in [`doctor-holiday-praesentation.pptx`](doctor-holiday-praesentation.pptx) (mit Sprechernotizen und Zeiten, ein PDF als Handout und Rückfall liegt daneben). Die Befehle der Schritte 2 bis 4 sind gegen die Pipeline und den Cluster der Läufe 107 bis 291 ausprobiert; `make demo` und `make smoke` (#233) sind gegen einen kind-Cluster gemessen (13 und 2 Sekunden); die Zeiten der Folien sind Schätzungen, bis die Proben in Abschnitt 6 eingetragen sind.

## 1. Zeitplan

| Zeit | Folien | Inhalt | Sprecher (Vorschlag) |
| :--- | :--- | :--- | :--- |
| 0:00 bis 2:15 | 1 bis 3 | Titel, Ziel und Kennzahlen, die App mit ihren vier Rollen | Jan |
| 2:15 bis 3:45 | 4 | Architektur: vier Vertrauenszonen | Jan |
| 3:45 bis 5:00 | 5 | Threat Modeling: DFD, STRIDE, Attack-Tree | Jan |
| 5:00 bis 6:30 | 6 | Sicherheitsfeatures der Anwendung | Noah |
| 6:30 bis 8:00 | 7 | Pipeline, Quality Gate, Signatur | Jan |
| 8:00 bis 9:00 | 8 | Kubernetes-Härtung, Kyverno-Admission | Felix |
| 9:00 bis 9:45 | 9 | Nachweis: Traceability-Matrix | Felix |
| 9:45 bis 14:00 | (keine) | **Live-Demo** (Abschnitt 3, 3:30) und 0:45 Puffer | alle drei, siehe unten |
| 14:00 bis 15:00 | 10, 11 | Lessons Learned, Fazit, Fragen | Noah |

Der Sprecherplan ist ein Vorschlag nach der Arbeit im Projekt (Jan: Threat Model, Pipeline, Kubernetes; Noah: Backend und Frontend; Felix: Autorisierung, Secrets, Abhängigkeiten); ändert ihn nach Bedarf, jede Person sollte mindestens zwei Minuten sprechen. Die Zeiten stehen auch in den Sprechernotizen jeder Folie und ergeben 10:45, mit der Demo (3:30) 14:15, also 0:45 Puffer: Wird es trotzdem knapp, kürzt die Demo (siehe „Zeitreserve“). **Sprecherplan und Zeiten sind nicht geprobt.** Die Probe mit der Stoppuhr (mindestens zweimal) steht noch aus, siehe Abschnitt 6.

## 2. Vor der Prüfung (Checkliste)

Eine Stunde vorher, auf dem Rechner, der in der Prüfung benutzt wird:

- [ ] Docker läuft, `docker info` antwortet.
- [ ] Werkzeuge vorhanden: `make`, `kind`, `kubectl`, `cosign` (v3.1.4), `openssl`, `curl`, `git`. Unter Windows in Git Bash arbeiten, **nicht** im PowerShell-`bash` (das startet WSL).
- [ ] Aktueller `main`: `git pull`, Arbeitsverzeichnis sauber.
- [ ] Die Image-Referenzen liegen in `reports/images/<image>/image-ref.txt`, **vor** dem Vorwärmen: `make up IMAGE_SOURCE=registry` prüft und deployt genau diese Digests und bricht ohne die Dateien ab (`missing reports/images/backend/image-ref.txt`), ebenso Schritt 3. Auf einem frisch geklonten Rechner gibt es `reports/` nicht (es ist in `.gitignore`); die Referenzen kommen aus dem Evidence-Branch, die neueste Datei pro Image:

  ```sh
  git fetch origin evidence
  for c in backend frontend; do
    f=$(git ls-tree --name-only origin/evidence "evidence/$c/run/" | grep -- '-image-ref.txt$' | sort | tail -1)
    mkdir -p "reports/images/$c" && git show "origin/evidence:$f" > "reports/images/$c/image-ref.txt" && echo "$c: $f"
  done
  ```

  Der Dateiname enthält den Commit (`00311-2f7ea52-image-ref.txt`); er muss gleich `git rev-parse --short origin/main` sein, also aus dem **aktuellsten** Lauf auf `main` stammen, sonst passen Image und Manifeste nicht zusammen (wir hatten das mit einem alten Digest: das Backend verlangte ein entferntes Secret und stürzte ab). Der Lauf muss grün sein und seinen `evidence`-Job beendet haben.
- [ ] Cluster vorgewärmt, **mit der Registry-Quelle**: `make down` und `make up IMAGE_SOURCE=registry` einmal ganz durchlaufen lassen (der erste Lauf braucht einige Minuten, das ist der Abschnitt „vorgewärmt“ der Aufgabe). Nur auf diesem Weg ist Kyverno installiert, und nur dann zeigt Schritt 3 die Admission (`make up` ohne Argument baut die Images lokal und installiert Kyverno nicht, D-05). Danach **ein zweites `make up IMAGE_SOURCE=registry`** zur Probe: es ist wiederholbar.
- [ ] Nach dem Vorwärmen **niemand anmelden und weder `make demo` noch `make smoke` ausführen**: `make demo` muss in der Prüfung der erste Login sein, sonst verweigert es den Lauf (dann vorher `make down && make up IMAGE_SOURCE=registry`). Ein zweites `make up` setzt die Datenbank nicht zurück, es ändert nichts. Eine Probe von `make demo` also auf einem anderen Rechner oder mit anschließendem `make down && make up IMAGE_SOURCE=registry`. Immer **mit** `IMAGE_SOURCE=registry` neu bauen: ein `make up` ohne Argument deployt lokale, unsignierte Images ohne Kyverno, und Schritt 3 scheitert dann („deploy with IMAGE_SOURCE=registry“). Registrierungen sind auf 10 pro IP und Stunde begrenzt; Schritt 1 braucht vier.
- [ ] Eine Authenticator-App liegt auf dem Handy bereit, falls in Schritt 1 auch als Ärztin im Browser angemeldet werden soll. Das TOTP-Geheimnis der Ärztin gibt es erst in der Prüfung: `make demo` legt sie live an und gibt es dann aus (siehe Schritt 1). Der Patient braucht keinen zweiten Faktor, er kann das Angebot ablehnen.
- [ ] Das Gate-Demo ist **kein** Live-Teil: Lauf-Link als Browser-Tab geöffnet (siehe Schritt 2).
- [ ] Browser-Tabs: Repository, Actions-Lauf des Demos, `docs/report/traceability.md`, `https://doctorholiday.localhost` (das selbstsignierte Zertifikat einmal akzeptieren, D-06).
- [ ] Terminal mit großer Schrift, ein Fenster, vorbereiteter Verlauf (Befehle aus diesem Skript in der Pfeil-nach-oben-Liste).
- [ ] Ersatz: Bildschirmaufnahmen aller vier Schritte (Abschnitt 5) auf dem Rechner und auf einem USB-Stick, dazu das PDF der Folien.
- [ ] Repository und GHCR-Pakete bleiben **öffentlich** (Teamentscheidung, D-14; TH-61 ist akzeptiert). Deshalb lassen sich die Images ohne `docker login` ziehen, und `IMAGE_SOURCE=registry` braucht kein Token. Wären sie zur Prüfung doch privat, vorher `docker login ghcr.io` (für `cosign verify`) und `GHCR_USER` und `GHCR_TOKEN` (Token mit `read:packages`) für `make up IMAGE_SOURCE=registry` setzen, siehe `infrastructure/k8s/README.md`, und den Pull einmal testen. Der Dozent ist bereits Mitarbeiter im Repository (Rolle Write; „Maintain“ gibt es bei GitHub für ein persönliches Konto nicht).

## 3. Die Demo (3:30)

Jeder Schritt: Befehl, was dabei gesagt wird, was zu sehen sein muss, und die Rückfallebene. Die Demo hat keine eigene Folie: nach Folie 9 zum Terminal wechseln, danach weiter mit Folie 10.

### Schritt 1: die App im Cluster (1:30)

Der Cluster läuft schon (vorgewärmt). Die Konten legt `make demo` live an, es ist der erste Login auf dem frischen System:

```sh
make demo
```

*Sagen:* „Ohne Hintertür, nur über die öffentliche API: der erste Login auf dem frischen System wird Admin und muss zuerst MFA einrichten, der Admin lädt eine Ärztin ein, die Ärztin nimmt die Einladung mit dem Token an, richtet ihr MFA ein und setzt ihre Sprechzeiten, dann registriert sich ein Patient. Die Passwörter sind zufällig und stehen nur hier im Terminal, nirgends im Repository.“
*Erwartet:* 20 Zeilen `ok`, dann `Demo ready` mit den drei Konten (gemessen 13 Sekunden). Passwort des Patienten notieren.
*Dann im Browser:* <https://doctorholiday.localhost>, Zertifikatswarnung bestätigen, als Patient anmelden, das MFA-Angebot mit „Ohne zweiten Faktor fortfahren“ überspringen, „Termin buchen“, eine Uhrzeit bei Dr. Erika Mustermann wählen, Grund wählen, „Termin verbindlich buchen“. Auf den Nüchtern-Hinweis zeigen. *Erwartet:* „Ihr Termin ist gebucht“.
*Optional, als Ärztin:* das `TOTP secret` der Ärztin aus der Ausgabe von `make demo` von Hand in die Authenticator-App eintragen, dann im Browser als Ärztin anmelden und den Code aus der App eingeben. Das kostet etwa eine halbe Minute; nur zeigen, wenn die Zeit reicht.
*Rückfall:* Aufnahme von Schritt 1. Bricht `make demo` mit „this cluster is not fresh“ ab, hat sich vorher schon jemand angemeldet: dann ohne Demo-Konten weiter (im Browser ein Konto registrieren) und auf die Aufnahme verweisen; ein neuer Cluster (`make down && make up IMAGE_SOURCE=registry`, nicht das `make down && make up` aus der Fehlermeldung, sonst fehlt Kyverno für Schritt 3) dauert zu lange. Bricht `make demo` später ab (etwa am Registrierungslimit), gibt es die bis dahin angelegten Zugangsdaten aus, mindestens die des Admins: der Cluster bleibt bedienbar (Admin-Anmeldung, Einladung über die Admin-Seite), für die Buchung auf die Aufnahme verweisen.
*Optional, wenn Zeit bleibt:* `make smoke` (nach `make demo` **ohne** `EXPECT_FIRST_ADMIN=1`): ein Cross-Site-Schreibzugriff bekommt 403, derselbe Termin ein zweites Mal ergibt 409, das Audit-Log bleibt dem Patienten verschlossen. Erwartet: 25 Zeilen `PASS`, zwei `INFO`, `Smoke test passed.` (2 Sekunden). In der Pipeline läuft derselbe Test auf einem frischen Cluster.

### Schritt 2: das Quality Gate blockiert ein Secret (0:45, aufgezeichneter Lauf)

Im Browser den Lauf öffnen: <https://github.com/jankrus/doctorholiday/actions/runs/45626604342> (Demo `secret`).

*Sagen:* „Wir haben ein Token-förmiges Geheimnis in die Historie einer Wegwerf-Kopie gesetzt und die echten Scans und das echte Gate laufen lassen. Der Lauf ist absichtlich rot. In der Zusammenfassung steht `Quality gate: BLOCKED` und `FAIL` bei Gitleaks; der Schritt ‚Check that the gate decided as expected‘ ist grün: genau diese Regel hat blockiert und keine andere.“ Dann kurz die Läufe für [Schwachstelle](https://github.com/jankrus/doctorholiday/actions/runs/45626611223) und [unsigniertes Image](https://github.com/jankrus/doctorholiday/actions/runs/45626616466) nennen und die grüne Kontrolle [clean](https://github.com/jankrus/doctorholiday/actions/runs/45626597215).
*Erwartet:* Tabelle mit einer Zeile `**FAIL**`.
*Rückfall:* `docs/architecture/quality-gate.md` zeigt die Tabelle der vier Läufe; die Berichte liegen als `demo-secret-…` im Evidence-Branch.

### Schritt 3: Signatur und Admission (0:45)

```sh
ref=$(cat reports/images/backend/image-ref.txt)
cosign verify --key infrastructure/signing/cosign.pub --insecure-ignore-tlog=true "$ref"
make verify-admission
```

*Sagen:* „Das Image wird per Digest referenziert, nicht per Tag. Die Signatur prüfen wir mit dem öffentlichen Schlüssel aus dem Repository, ohne Netz-Transparenzlog; das ist in der Doku als Abweichung D-10 begründet. Und der Cluster prüft selbst: Kyverno lässt nur signierte Images zu. Der Test zeigt drei Fälle: das signierte Image kommt durch, derselbe Inhalt mit einem unsignierten Digest und ein fremdes Image werden abgewiesen.“ Optional: `cosign tree "$ref"` zeigt Signatur und SBOM als Attestation neben dem Image.
*Erwartet:* `The signatures were verified against the specified public key`, danach zum Schluss `admission check: unsigned and foreign images are refused, the signed image is admitted`.
*Rückfall:* `evidence/backend/signing/<lauf>-verify-backend.json` und `…-tree-backend.txt` aus dem Evidence-Branch zeigen; der Deploy-Job eines Laufs auf `main` enthält die Ausgabe der Admission-Prüfung.
*Voraussetzung:* der Cluster wurde mit `IMAGE_SOURCE=registry` gebaut und `reports/images/backend/image-ref.txt` existiert (Checkliste).

### Schritt 4: NetworkPolicy-Test (0:30)

```sh
make verify
```

*Sagen:* „Eine Verbindung, die blockiert ist, beweist nur etwas, wenn das Werkzeug funktioniert. Deshalb zeigt der Test Kontrollen, drei Verbindungen, die blockiert sein müssen, und drei, die gehen müssen.“
*Erwartet:* `PASS  throwaway pod -> postgres:5432 is blocked`, `PASS  backend -> example.com:443 is blocked`, `PASS  backend -> postgres:5432 works` (etwa 15 Sekunden).
*Rückfall:* Aufnahme; oder `evidence/backend/run/<lauf>-test-netpol-*.txt`.

### Zeitreserve und Extras

Die vier Schritte ergeben 3:30. Fehlt Zeit, **Schritt 4 streichen**, Schritt 2 und 3 sind die stärksten Belege und bleiben. Bleibt Zeit, zeigt der Pod-Check die laufenden Pods statt der Manifeste:

```sh
python3 scripts/check_pod_security.py < <(kubectl --context kind-doctorholiday -n doctorholiday get pods -o json) | tail -3
```

*Sagen:* „Nicht die Manifeste, die laufenden Pods: keine Privilegien-Erhöhung, schreibgeschütztes Dateisystem, alle Capabilities entfernt. Das Skript prüft 36 Punkte an allen Pods und läuft auch in der Pipeline.“ *Erwartet:* am Ende `Pod security checks passed.`

## 4. Mögliche Fragen des Prüfers

| Frage | Antwort in einem Satz | Fundstelle |
| :--- | :--- | :--- |
| Wie ist die MFA umgesetzt, und was ist ihre Schwäche? | TOTP, Pflicht für Praxisteam, Ärzte und Admin, das Geheimnis liegt verschlüsselt in der Datenbank, zehn Wiederherstellungscodes werden einmal angezeigt; Patienten können sie freiwillig einrichten. Schwäche: TOTP ist in Echtzeit phishbar, Produktion wäre WebAuthn. | Doku Kapitel d (SR-09), Attack-Tree 1.1.2.2.1 |
| Warum Alpine mit Shell im Backend-Image? | Für Python 3.12 gibt es kein kostenloses Distroless- oder Chainguard-Image; Pip und Wheel sind entfernt, Nicht-Root, schreibgeschützt. | D-03 |
| Warum kein Transparenzlog (Rekor)? | Schlüsselbasierte Signatur, ein öffentlicher Eintrag würde Image-Namen veröffentlichen und die Prüfung vom Netz abhängig machen; die Abgabe wird offline geprüft. | D-10, signing.md |
| Was, wenn jemand `kubectl apply` direkt ausführt? | Kyverno prüft bei der Admission die Signatur: ein unsigniertes oder fremdes Image wird abgewiesen (Schritt 3). Das gilt für den Weg mit `IMAGE_SOURCE=registry`; der lokale Build ist unsigniert. | D-05, signing.md |
| Woher kommt die Ärztin? | Nur aus einer Einladung des Admins (#55); `make demo` geht denselben Weg über die API, ohne Seed-Daten oder Datenbankzugriff. | #180, scripts/demo-setup.sh |
| Wer wird Admin? | Der erste, der sich nach dem Deployment einloggt (Vorgabe §4); deshalb legt `make demo` den Admin direkt nach `make up` an. Weitere Praxis-Konten entstehen nur über Einladungen. | D-07, roles-and-permissions.md |
| Wie setzt man ohne E-Mail ein Passwort zurück? | Die Praxis stellt nach Identitätsprüfung einen Einmalcode aus (15 Minuten, nur als Hash gespeichert); ein Anrufer, der die Praxis täuscht, ist als Restrisiko TH-89 benannt. | BR-25, C-01.7 |
| Wie greift ein Admin auf Termindaten zu? | Nur mit einer befristeten Freigabe von 30 Minuten und Zweck (TBAC), jeder Zugriff und das Ablaufen werden im Audit-Protokoll festgehalten. | C-02.5, A19 |
| Woher wisst ihr, dass das Gate wirklich blockiert? | Drei absichtlich fehlgeschlagene Läufe, jeder blockiert aus genau dem erwarteten Grund; ein echter Lauf wurde ebenfalls blockiert. | Schritt 2, quality-gate.md |
| Warum ist das Repository öffentlich? | Die Aufgabe sagt nur „am besten privat“. Ein privates Repository im Free-Plan hat 2.000 Actions-Minuten im Monat (die Pipeline braucht rund 13 pro Lauf), erzwingt unser Ruleset nicht, und die Images wären nicht mehr ohne Token ziehbar. Restrisiko: Code und Doku sind für alle lesbar; Geheimnisse (Gitleaks über die ganze Historie) und Patientendaten liegen nicht darin. TH-61 ist akzeptiert. Der Dozent hat bereits Zugriff auf das Repository. | D-14, repository_configuration.md |
| Warum Traefik statt ingress-nginx? | ingress-nginx wird eingestellt. | ADR-005 |
| Wie ist die Evidence organisiert? | `evidence/<image>/<typ>/<lauf>-<sha>-<datei>`, nichts wird überschrieben; vor der Abgabe auf `main` übernommen. | Doku Kapitel f, D-09 |
| Was war das größte Problem? | Der erste echte Pipeline-Lauf fand sechs Fehler, die lokal nicht auffielen; die Scanner scannten ihre eigenen Berichte. | Doku Kapitel g |
| Was würdet ihr in Produktion anders machen? | Zertifikat einer echten CA, mTLS im Cluster, verschlüsselte Volumes, WebAuthn statt TOTP, Pflicht-Statusprüfungen im Ruleset. | Kapitel e |

## 5. Rückfall-Aufnahmen

Für jeden Schritt eine kurze Bildschirmaufnahme (Windows: Xbox Game Bar mit `Win` + `G`, oder OBS), jeweils auf einem **frisch gestarteten** Cluster aufgenommen. Große Dateien nicht ins Repository, sondern auf USB-Stick und in das Team-Laufwerk.

| Datei | Inhalt | Aufgenommen | Von |
| :--- | :--- | :--- | :--- |
| `01-app-buchung.mp4` | `make up`, `make demo`, Buchung im Browser | offen | |
| `02-gate-secret.mp4` | Lauf `secret` im Browser, Zusammenfassung | offen | |
| `03-cosign-admission.mp4` | `cosign verify` und `make verify-admission` | offen | |
| `04-netpol.mp4` | `make verify` | offen | |

## 6. Probe mit der Stoppuhr

Mindestens zwei vollständige Durchläufe, beide mit Stoppuhr und laufender Demo. Ergebnis hier eintragen. **Bisher nicht durchgeführt.**

| Datum | Durchlauf | Gesamtzeit | Folien | Demo | Probleme |
| :--- | :--- | :--- | :--- | :--- | :--- |
| offen | 1 | | | | |
| offen | 2 | | | | |
