# JARVIS Briefing — 2026-05-23 (Samstag)

## ⚠ Sofort-Aufmerksamkeit

- **VPS-Disk-Sprung: 51 % → 65 % in 24 h** (gestern 49 GB, heute 62 GB belegt — +13 GB). Noch 33,8 GB frei, kein akuter Engpass, aber bei gleichem Tempo wäre die Platte in ~2,5 Tagen voll. Annahme: einmaliger Effekt der gestrigen 4 PR-Merges (AIGG #33/#35/#36, Auryx #4/#5) → neue Docker-Build-Layer + alte Images blieben liegen. Empfehlung: `docker image prune` prüfen (siehe Vorschläge). Kein Handlungsdruck heute, aber morgen erneut kontrollieren.

## BugOps

Aktives Board: `BugOps-Board-2026-05-22.md` — 4 offene Punkte, **keiner überfällig**:

- **BO-06 🔴** — Next.js `middleware`→`proxy` deprecated (AIGG). Priorität niedrig, nur Build-Warnung, kein Bruch. Beim nächsten Next-Touch einplanen.
- **BO-08 🟡** — Stripe-Härtung Teil 2 (Account-Assertion-Helper + `/api/health/deep`). Priorität mittel. Blockiert: braucht die beiden `acct_…`-IDs von Gottfried.
- **BO-04 🟡** — Restpunkt: AIGG_POSTGRES_URL-Cross-DB-Pattern dokumentieren (niedrig). NEON-6 + Stripe-Bump sind ✅.
- **BO-03 🟡** — *ungeprüfte Inkonsistenz:* führt `next 16.2.4→16.2.6` und `next-intl 4.9.1→4.9.2` als offene Dependabot-PRs. BO-05 hat genau diese Pakete bereits via PR #33 gepatcht (next 16.2.6, next-intl 4.12.0, gemergt). BO-03 ist damit faktisch erledigt — Status sollte auf 🟢 gesetzt oder als Dublette zu BO-05 geschlossen werden.

## Infrastruktur

**VPS 145.223.80.78 — erreichbar, funktionsfähig.**
- Uptime 21 Tage, Load 0.10 / 0.18 / 0.10 — idle.
- RAM: 5,35 GB von 7,9 GB verfügbar. Swap 1,56 GB belegt (unkritisch).
- Disk: **65 % belegt** (62 GB / 95,8 GB) — siehe Sofort-Aufmerksamkeit, Tagessprung beobachten.
- Docker: Connector meldet weiter "docker not available" (sieht den Socket nicht — Connector-Limit, kein echter Ausfall). Container-Status daher **ungeprüft**.

**n8n — erreichbar, 51 Workflows abrufbar.**
- 45 aktiv (ON), 6 bewusst deaktiviert (OFF): GitHub Deploy Webhook v1.1, [AURYX] Cinematic Director v3.0, [AURYX] Content Engine Universal, [AURYX] Voice Content Bot v1, DJ Lyros Daily Suno Pipeline, [ARCHIVED] Intro Orchestrator v1 — unverändert ggü. gestern, kein Fehler.
- Service-Detailstatus erneut "Check manually" (Connector-Limit), Workflow-Liste lief aber sauber durch → n8n läuft. Ausführungs-Fehler (`list_executions`) nicht im Detail geprüft.

## Heute

**Termine:** Keine Termine im Primärkalender (gottfried.hammerl@auryx.cloud) — Samstag frei.

**Mails (letzte 48 h, Posteingang) — 7 Threads, fast alles Werbung/Newsletter:**
- ⚠ `stripe.com` — "€25.00 payment to HeyGen … unsuccessful **again**" (21.05.). HeyGen-Abo-Karte wurde **zum wiederholten Mal abgelehnt**. Kein Geschäftsrisiko, aber Gottfrieds Zahlungsmittel klemmt — bei Bedarf Karte aktualisieren oder Abo kündigen.
- `juergenhoeller.de` — "Power-Days München", Coaching-Einladung nach Telefonat (IMPORTANT, unread). Kein Handlungsdruck — schon im Briefing 22.05. notiert.
- `Neon` — Changelog 62 (Newsletter).
- `Google Cloud` — VC-AMA-Einladung 27.05. (Promo).
- `LinkedIn`, `TikTok Ads`, `HeyGen` ("2 months in") — Werbung, ignorierbar.

## Projekte

**Auryx** — Plattform live auf VPS, Vercel ausgemustert. Sprint Deploy-Foundation Phase 0–5 ✅. Gestern abgeschlossen: NEON-6 (alte `aigg`-DB gedroppt), Stripe-SDK 20→22 (PR #3/#5), 6 Vulns in `auryx-website` → 0 (PR #4), Stripe apiVersion-Pin. Offen nur noch BO-08 Teil 2 (Account-Assertion). Risiko: keines erkennbar.

**AIGG (Verein i. Gr.)** — App live, Neon-Trennung abgeschlossen. Gestern: 16 Vulns → 0 (PR #33), Stripe v22 (#35) + apiVersion-Pin (#36), CodeQL bewusst entfernt (PR #34, Option C), Branch-Cleanup (8 Remote-Branches weg). Repo damit aufgeräumt. Risiko: bewusst kein Code Scanning mehr — bei späterem Bedarf GHAS oder Public-Repo nötig (dokumentiert in BO-01).

**jarvis-voice-assistant** — keine Aktivität seit ~14.04. Annahme: weiter bewusst pausiert.

## Vorschläge

1. **VPS-Disk prüfen** (Zeitkritik): Belegung auf der VPS gegenchecken und ggf. aufräumen — `ssh root@145.223.80.78 'df -h / && docker system df'`. Falls alte Build-Layer der Grund sind: `ssh root@145.223.80.78 'docker image prune -f'`. Klärt, ob der +13-GB-Sprung einmalig (gestrige Deploys) oder ein Leck ist.
2. **BugOps-Board bereinigen** (Hygiene, Abhängigkeit): BO-03 auf 🟢 setzen bzw. als Dublette zu BO-05 schließen — die Pakete sind längst gepatcht. Hält das Board konsistent.
3. **BO-08 Teil 2 anstoßen** (Projekterfolg/Robustheit): Account-Assertion-Helper umsetzen, sobald Gottfried die beiden `acct_…`-IDs (Auryx + AIGG) bereitstellt — schützt vor stiller Key-Verwechslung zwischen LLC und Verein.
