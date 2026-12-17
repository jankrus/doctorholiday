# Doctor Holiday 🩺🏖️

**Doctor Holiday** ist eine kleine, aber vollständige Webanwendung (bestehend aus Frontend und Backend), die als Terminbuchungssystem für eine Arztpraxis dient. Dieses Repository wurde im Rahmen der Prüfungsleistung „Security by Design“ (STG-TINF24F) entwickelt.

Der Schwerpunkt dieses Projekts liegt nicht primär auf der reinen Funktionalität, sondern auf **Security by Design** und einer vollständig nachvollziehbaren, reproduzierbaren Lieferkette (Supply Chain). Vom ersten Commit bis zum Deployment auf einem lokalen Kubernetes-Cluster sind verschiedene Sicherheitsmechanismen tief in den Entwicklungsprozess integriert.

### 🛡️ Core Security Features & DevSecOps

* **Threat Modeling:** Umfassende Bedrohungsanalyse mittels Systemmodellierung (DFD), STRIDE und Attack-Trees zur Identifikation und Mitigation potenzieller Schwachstellen.
* **Sichere CI/CD-Pipeline:** Automatisierte Workflows bei Änderungen am Main-Branch. Die Pipeline umfasst die Erstellung von Software Bill of Materials (SBOMs), Static Application Security Testing (SAST), Software Composition Analysis (SCA) und automatisiertes Secret-Scanning.
* **Image Signing & Quality Gates:** Container-Images werden signiert und verifiziert. Strenge Quality Gates verhindern den Build bei kritischen Findings (CVSS $\ge7.0$) oder fehlenden Signaturen.
* **Kubernetes Security:** Umsetzung des Least-Privilege-Prinzips im Cluster durch dedizierte Namespaces, minimale Service Accounts, restriktive Network Policies und gehärtete Security Contexts (z. B. `runAsNonRoot: true`, `readOnlyRootFilesystem: true`).
* **Secure Coding:** Fokus auf saubere Fehlerbehandlung, strenge Eingabevalidierung und eine sichere Authentifizierung ohne hartcodierte Secrets.

## Inhalt

1. [Überblick](#überblick)
2. [Voraussetzungen](#voraussetzungen)
3. [Schnellstart: `make up`](#schnellstart-make-up)
4. [Makefile-Ziele](#makefile-ziele)
5. [Tests und Scanner lokal ausführen](#tests-und-scanner-lokal-ausführen)
6. [Pipeline, Images und Evidence](#pipeline-images-und-evidence)
7. [Offline-Weg und Fehlerbehebung](#offline-weg-und-fehlerbehebung)
8. [Repository-Struktur](#repository-struktur)
9. [Dokumentation](#dokumentation)

## Überblick

![Architektur](docs/architecture/architecture.png)

| Komponente | Technik |
| :--- | :--- |
| Frontend | React 19, TypeScript, Vite, ausgeliefert von `nginx-unprivileged` (Port 8080) |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (synchron), Argon2id, TOTP; Paketverwaltung mit `uv` |
| Datenbank | PostgreSQL 16, getrennte Rollen für Schema-Besitzer und Anwendung |
| Authentifizierung | serverseitige Sessions im Cookie `__Host-dh_session` (`HttpOnly; Secure; SameSite=Strict`), kein JWT im Browser |
| Cluster | lokaler [kind](https://kind.sigs.k8s.io/)-Cluster, Calico (erzwingt NetworkPolicies), Traefik als Ingress mit TLS |
| Pipeline | GitHub Actions, GHCR, Syft, Semgrep, Trivy, Gitleaks, cosign |

Die Entscheidungen dahinter stehen in den [ADRs](docs/architecture/adr/); Abweichungen von der Aufgabenstellung in [docs/report/deviations.md](docs/report/deviations.md). Welche Anforderung und welche Bedrohung wo umgesetzt und wie belegt ist, zeigt die [Traceability-Matrix](docs/report/traceability.md).

## Voraussetzungen

Getestet auf Linux und macOS. **Unter Windows WSL2 (Ubuntu) mit der WSL-Integration von Docker Desktop verwenden**, die Befehle laufen dann im WSL-Terminal.

| Werkzeug | Version | Installation |
| :--- | :--- | :--- |
| Docker (Daemon läuft) | mit BuildKit (aktuelle Docker Engine / Docker Desktop) | <https://docs.docker.com/engine/install/> |
| kind | `v0.33.0` (festgelegt in `infrastructure/kind/versions.env`) | <https://kind.sigs.k8s.io/docs/user/quick-start/#installation> |
| kubectl | höchstens eine Minor-Version Abstand zu Kubernetes 1.35 | <https://kubernetes.io/docs/tasks/tools/> |
| make, bash, openssl, curl, git | übliche Versionen | Paketverwaltung des Systems |
| python3 | 3.x, nur für `make demo`, `make smoke` und die Auswertung der Scanner (`make up` braucht es nicht) | Paketverwaltung des Systems |
| cosign | 3.x (die Pipeline nutzt v3.1.4), für `make up IMAGE_SOURCE=registry`, `make package` und zum manuellen Prüfen der Signaturen; `make up` mit dem Standard (lokaler Build) braucht es nicht | <https://docs.sigstore.dev/cosign/system_config/installation/> |
| gh | optional, nur für `make evidence` | <https://cli.github.com/> |

Frei sein müssen die Ports **80 und 443** auf `127.0.0.1` (der kind-Knoten bindet sie nur an localhost). `make check-tools` prüft, ob alles vorhanden ist.

Der Cluster braucht für Calico, Traefik, PostgreSQL und die Anwendung einige GB Arbeitsspeicher; Docker Desktop entsprechend ausstatten.

## Schnellstart: `make up`

```sh
git clone https://github.com/jankrus/doctorholiday.git
cd doctorholiday
make up
```

`make up` ist idempotent und führt der Reihe nach aus: prüft die Werkzeuge, erstellt den kind-Cluster, installiert Calico und Traefik (Manifeste per Prüfsumme bzw. Digest festgelegt), legt den Namespace `doctorholiday` mit Pod Security `restricted` an, erzeugt die Secrets zur Laufzeit (nichts davon liegt im Repository), baut die Images aus dem Checkout und lädt sie in den Cluster, wendet die Manifeste an, führt die Datenbank-Migrationen aus und wartet, bis alles bereit ist. Am Ende steht:

```
Ready
  https://doctorholiday.localhost  (self-signed certificate: accept the browser warning or use curl -k)
```

Der erste Lauf dauert rund **15 Minuten** (Image-Downloads und die Docker-Builds von Frontend und Backend; gemessen mit warmem Docker-Cache, [Trockenlauf](docs/report/dry-run.md)); ein zweiter Lauf verändert nichts und braucht etwa 35 Sekunden.

1. **Demo-Konten anlegen: `make demo`**, direkt nach `make up` ([#180](https://github.com/jankrus/doctorholiday/issues/180)). Das Skript `scripts/demo-setup.sh` benutzt nur die öffentliche API, wie ein Browser: der erste Login auf dem frischen System wird `ADMIN` (Prüfungsvorgabe §4, [#15](https://github.com/jankrus/doctorholiday/issues/15)) und richtet MFA ein, der Admin lädt eine Ärztin ein, die Einladung wird mit dem Token angenommen, die Ärztin meldet sich an, richtet MFA ein und setzt ihre Sprechzeiten (Montag bis Freitag, 08:00 bis 17:00 Uhr), zuletzt registriert sich ein Patient. Am Ende stehen E-Mail und Passwort der drei Konten im Terminal, für Admin und Ärztin auch das TOTP-Geheimnis (für eine Authenticator-App). Die Passwörter sind bei jedem Lauf zufällig und werden **nur angezeigt, nirgends gespeichert**: gleich notieren.
2. **<https://doctorholiday.localhost> öffnen** (`*.localhost` löst überall auf `127.0.0.1` auf, ein Eintrag in der hosts-Datei ist nicht nötig). Das Zertifikat ist selbstsigniert, die Browserwarnung muss einmal bestätigt werden (Abweichung D-06). Als Patient anmelden und unter „Termin buchen“ einen Termin bei Dr. Erika Mustermann buchen.
3. Prüfen, dass die Anwendung und die Netzwerkrichtlinien greifen: `make smoke` (bucht über die API einen Termin bei der Demo-Ärztin und prüft, dass derselbe Termin kein zweites Mal gebucht werden kann) und `make verify`.
4. Aufräumen: `make down` löscht den Cluster samt Daten.

`make demo` verweigert den Lauf, wenn sich vorher schon jemand angemeldet hat (dann ist jemand anderes Admin, und das Skript kann keine Ärztin einladen: `make down && make up && make demo`), und gegen einen anderen Host als `doctorholiday.localhost` (außer mit `DEMO_ALLOW_OTHER_HOST=1`). Wer ohne Demo-Konten arbeiten will, registriert sich stattdessen direkt nach `make up` selbst und meldet sich an; dieses Konto wird dann Admin. Registrierungen sind auf 10 pro IP-Adresse und Stunde begrenzt (BR-03): `make demo` und `make smoke` brauchen je zwei, wer auf demselben Cluster oft probt, wartet eine Stunde oder beginnt mit `make down && make up` neu.

> **Restrisiko:** Wer nach dem Deployment als Erstes einen Login schafft, wird Admin. Deshalb ist `make demo` (oder der eigene Login) der Schritt direkt nach `make up`; die Begründung steht in [roles-and-permissions.md](docs/architecture/roles-and-permissions.md#bootstrapping-the-first-admin).

`STAFF`- und `DOCTOR`-Konten entstehen im Cluster nur über Einladungen eines Admins (FR-02, [#55](https://github.com/jankrus/doctorholiday/issues/55)), so wie `make demo` es tut. Die lokalen Seed-Daten (`make -C backend seed`, siehe [backend/README.md](backend/README.md#seed-data)) laufen absichtlich nur gegen eine lokale Datenbank, nie im Cluster.

Lokale Entwicklung ohne Cluster (Datenbank, Backend und Frontend aus dem Quellcode, oder alles in Containern mit `make dev`), manuelle Testszenarien und Fehlerbehebung: [docs/development/local-testing.md](docs/development/local-testing.md). Details zum Cluster: [infrastructure/k8s/README.md](infrastructure/k8s/README.md).

## Makefile-Ziele

`make help` listet alle Ziele. Die wichtigsten:

| Ziel | Wirkung |
| :--- | :--- |
| `make up` | Cluster, Ingress, Secrets, Images, Manifeste, Warten; endet mit `Ready` |
| `make down` | löscht den kind-Cluster und alles darin |
| `make demo` | legt auf einem frischen Cluster über die API Admin, Ärztin mit Sprechzeiten und Patient an und zeigt deren Zugangsdaten einmal an |
| `make smoke` | Smoke-Test über den Ingress: Sicherheits-Header, CSRF, erster Admin mit MFA, Patient bucht einen Termin, ein belegter Termin ergibt `409` |
| `make verify` | beweist, dass die NetworkPolicies durchgesetzt werden (3 blockiert, 4 erlaubt) |
| `make status`, `make logs` | Zustand und aktuelle Logs der Anwendung |
| `make cluster`, `cni`, `ingress`, `namespace`, `secrets`, `db-config`, `images`, `deploy`, `wait` | die Einzelschritte von `make up` |
| `make test`, `make lint` | Tests und Linter von Backend und Frontend |
| `make sast-sql` | Semgrep-Regeln des Projekts gegen den Backend-Code |
| `make check-pinning`, `make lint-actions` | prüft, dass Actions per Commit-SHA und Images per Digest festgelegt sind; actionlint und zizmor für die Workflows |
| `make db-up`, `db-down`, `db-reset`, `test-db` | lokale Datenbank für die Entwicklung |
| `make evidence RUN_ID=<id>` | lädt die Berichte eines Pipeline-Laufs nach `evidence/` (braucht `gh`) |
| `make evidence-sync` | kopiert den Branch `evidence` nach `evidence/` für die Abgabe |
| `make package TEAM=<nr>` | baut `dist/team-<nr>.zip` aus dem letzten signierten Pipeline-Lauf; `make package-check TEAM=<nr>` prüft Aufbau, Prüfsummen, lädt die Images und sucht Geheimnisse; `make package-split TEAM=<nr>` verteilt es für Moodle auf höchstens drei ZIP-Dateien von 95 MB ([submission.md](docs/report/submission.md)) |

## Tests und Scanner lokal ausführen

```sh
make test          # Backend (pytest gegen PostgreSQL, braucht Docker) und Frontend (Vitest)
make lint          # ruff, ESLint, Prettier
```

Backend und Frontend einzeln: [backend/README.md](backend/README.md) und [frontend/README.md](frontend/README.md).

Die Scanner der Pipeline laufen als per Digest festgelegte Container-Images und sind ohne Installation auf dem Laptop reproduzierbar; die Berichte landen in `reports/<art>/` (nicht im Git):

```sh
scripts/scan.sh sbom      # CycloneDX-SBOM je Komponente (Syft), validiert
scripts/scan.sh sast      # Semgrep
scripts/scan.sh sca       # Trivy über die Lockfiles
scripts/scan.sh secrets   # Gitleaks über die gesamte Historie
```

## Pipeline, Images und Evidence

Jede Änderung an `main` startet [`.github/workflows/ci-cd.yml`](.github/workflows/ci-cd.yml) (Beschreibung: [.github/workflows/README.md](.github/workflows/README.md)): Tests, SBOM, SAST, SCA und Secret-Scan; danach Build und Push nach GHCR, Signatur, Quality Gate, Deployment und Evidence. Pull Requests führen nur Tests, SBOM und Scans aus, nie Build, Signatur oder Deployment.

* **Images:** `ghcr.io/jankrus/doctorholiday-frontend` und `ghcr.io/jankrus/doctorholiday-backend`, Tags `<VERSION>` und `<VERSION>-<Kurz-SHA>` (Version aus `VERSION.txt`), nie `latest`. Die Pipeline arbeitet mit dem Digest; `digest.txt` und `image-ref.txt` liegen in der Evidence. `make up` baut die Images dagegen lokal aus dem Checkout (`IMAGE_SOURCE=local`), damit es ohne Registry-Zugang läuft.
* **Signaturen prüfen:** `cosign verify --key infrastructure/signing/cosign.pub --insecure-ignore-tlog=true ghcr.io/jankrus/doctorholiday-backend@sha256:<digest>` (der Digest steht in `evidence/<image>/run/…-image-ref.txt`); `cosign verify-attestation … --type cyclonedx` prüft das SBOM. Einzelheiten und Begründung ohne Transparenzlog: [signing.md](docs/architecture/signing.md). Ohne Rekor-Eintrag lässt sich das auch offline prüfen.
* **Die signierten Images lokal ausrollen:** `make up IMAGE_SOURCE=registry` (aus GHCR) oder `IMAGE_SOURCE=archive` (aus dem Abgabepaket, siehe [Offline-Weg](#offline-weg-und-fehlerbehebung)). `registry` nimmt die Digests aus `reports/images/<image>/image-ref.txt` (Artefakt `image-<image>` eines Pipeline-Laufs), prüft die Signaturen mit cosign und lässt den Cluster die Images aus GHCR ziehen. Die Pipeline macht dasselbe im `deploy`-Job, danach laufen Smoke-Test, NetworkPolicy-Test und Pod-Security-Check ([deployment.md](docs/report/deployment.md)).
* **Evidence:** `evidence/<image>/{run,sast,sbom,sca,secrets,signing}/<Laufnummer>-<Kurz-SHA>-<Datei>`, je Image ein Verzeichnis, alle Läufe nebeneinander. Die Pipeline schreibt sie in den Branch **`evidence`**, weil `main` per Ruleset nur über geprüfte Pull Requests änderbar ist (Abweichung D-09); vor der Abgabe kopiert `make evidence-sync` sie nach `main`. Siehe [evidence/README.md](evidence/README.md).

## Offline-Weg und Fehlerbehebung

**Ohne GHCR:** `make up` zieht keine Anwendungs-Images aus einer Registry, es baut sie aus dem Checkout und lädt sie mit `kind load` in den Cluster. Nötig bleiben die Downloads der Basis-Images, des kind-Knoten-Images und der Calico-/Traefik-Manifeste. **Aus dem Abgabepaket:** `repository.zip` entpacken (Ordner `doctorholiday/`, ohne `.git`) und dort `make up` ausführen, es gilt derselbe Weg wie oben. Die `.tar`-Dateien unter `Image/` sind die signierten Images der Pipeline: `docker load -i …`, die Image-ID ist der Wert in `digest.txt`, und `cosign verify` prüft die Signatur mit `cosign.pub` (siehe [submission.md](docs/report/submission.md)). Wer genau diese signierten Images statt eines lokalen Builds ausrollen will, ohne GHCR und ohne Docker-Build: `make up IMAGE_SOURCE=archive ARCHIVE_DIR=<Paket>/Image`. Das Ziel prüft die Archive gegen `SHA256SUMS`, `image-ref.txt` und `digest.txt`, lädt sie, bringt sie mit `kind load` in den Cluster und vergleicht dort die Schichten mit denen in Docker. **Die Signatur prüft es nicht** (sie liegt auf dem Registry-Digest, ein geladenes Image hat keinen): `IMAGE_SOURCE=registry` prüft sie, solange GHCR erreichbar ist.

| Problem | Lösung |
| :--- | :--- |
| `missing tool: …` | das Werkzeug installieren, siehe [Voraussetzungen](#voraussetzungen) |
| `Docker is installed but its daemon is not running` | Docker (Desktop) starten, bei Windows die WSL-Integration aktivieren |
| Port 80 oder 443 belegt (`address already in use` beim Erstellen des Clusters) | den anderen Dienst beenden (Webserver, anderer Cluster) und `make down && make up` |
| `https://doctorholiday.localhost did not answer in time` | `make status` und `make logs` ansehen; meist startet ein Pod noch (Calico oder Traefik); `make up` erneut ausführen |
| Calico wird nicht bereit | Docker mehr Arbeitsspeicher geben, `make down && make up` |
| Pods bleiben `Pending` oder `ImagePullBackOff` | `make images` erneut ausführen; die Images tragen den Tag `dev` und werden nie gezogen |
| Browser meldet ein ungültiges Zertifikat | erwartet (selbstsigniert, D-06); Warnung bestätigen oder `curl -k` verwenden |
| Login als Erstes verpasst | `make down && make up` setzt alles zurück, danach wird der nächste Login Admin |

## Repository-Struktur

| Pfad | Inhalt |
| :--- | :--- |
| `frontend/` | React-SPA und ihr `Dockerfile` |
| `backend/` | FastAPI-API, Migrationen, `openapi.yaml` (API-Vertrag), `Dockerfile` |
| `infrastructure/k8s/` | Kubernetes-Manifeste (Kustomize) |
| `infrastructure/kind/` | kind-Konfiguration, Traefik-Installation, festgelegte Versionen |
| `infrastructure/postgres/` | Rollen-Initialisierung und Migrationslauf der Datenbank |
| `.github/workflows/` | Pipeline-Konfiguration |
| `scripts/` | Hilfsskripte (Scans, Image-Build, Cluster, Evidence) |
| `evidence/` | Berichte der Pipeline-Läufe je Image |
| `docs/` | Architektur, Bedrohungsmodell, Bericht, Entwicklung, Präsentation |
| `VERSION.txt` | SemVer, wird als Image-Tag verwendet |
| `Makefile` | Blaupause des Projekts, `make up` liefert einen gesunden Cluster |

## Dokumentation

* Architektur und Anforderungen: [docs/architecture/](docs/architecture/) (Sicherheitsanforderungen SR-01 bis SR-11 in [security-requirements.md](docs/architecture/security-requirements.md))
* Bedrohungsmodell (DFD, STRIDE, Angriffsbaum): [docs/threat-model/](docs/threat-model/)
* Abweichungen von der Aufgabenstellung: [docs/report/deviations.md](docs/report/deviations.md)
* Konventionen und Regeln für Mitwirkende: [AGENTS.md](AGENTS.md)

### Project planning Kanban Board

[https://github.com/users/jankrus/projects/1/](https://github.com/users/jankrus/projects/1/)
