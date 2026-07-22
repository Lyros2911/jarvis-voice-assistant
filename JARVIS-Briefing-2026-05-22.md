# JARVIS Briefing — 2026-05-22 (Freitag)

## ⚠ Sofort-Aufmerksamkeit

- Nichts Kritisches.
- Korrektur (nachträglich, 2026-05-22): Die ursprüngliche Briefing-Version meldete "Sprint-Phase 5 offen" — das war falsch, basierte auf einer veralteten MEMORY.md-Index-Zeile. Phase 5 ist laut `project_sprint_2026_04_26_status.md` vollständig DONE (Deploy-Fix, 24 Vulns→0, Docs, Secrets, SSH-Hardening). Index-Zeile korrigiert.

## BugOps

- Kein aktives BugOps-Board im Workspace gefunden (kein `BugOps-Board-*.md` in `/Projects/active/`).
- Wirkung: Bug-/Aufgaben-Arbeit läuft aktuell ohne Tracker. Sobald ein Bug auftaucht → neues Board anlegen (CLAUDE.md §5).

## Infrastruktur

**VPS 145.223.80.78 — gesund.**
- Uptime 21 Tage, Load 0.00 / 0.01 / 0.04 — idle.
- RAM: 5,5 GB von 7,9 GB frei. Swap: 1,5 GB belegt (unkritisch, kein Druck).
- Disk: 51 % belegt (49 GB / 96 GB) — ausreichend Reserve.
- Annahme: Docker läuft normal — der Connector meldet "docker not available" (Connector sieht Docker-Socket nicht), n8n-Workflows ließen sich aber abrufen → Container-Stack aktiv. Docker-Detailstatus **ungeprüft**.

**n8n — erreichbar, Workflow-Liste abrufbar.**
- 51 Workflows, Großteil aktiv (ON). Service-Detailstatus meldete "Check manually" (ungeprüft), Workflow-Liste lief aber durch → n8n läuft.
- OFF (bewusst deaktiviert, kein Fehler — zur Info): GitHub Deploy Webhook v1.1, [AURYX] Cinematic Director v3.0, [AURYX] Content Engine Universal, [AURYX] Voice Content Bot v1, DJ Lyros Daily Suno Pipeline, [ARCHIVED] Intro Orchestrator v1.
- Keine Workflow-Fehler im Statusabruf ersichtlich. Ausführungs-Fehler (`list_executions`) heute nicht im Detail geprüft — bei Bedarf nachziehen.

## Heute

**Termine:** Keine Termine im Primärkalender (gottfried.hammerl@auryx.cloud) für heute.

**Mails (letzte 24 h, Posteingang):**
- `juergenhoeller.de` — "Power-Days in München": Einladung nach Telefongespräch (als IMPORTANT markiert, inhaltlich Marketing/Coaching-Einladung — kein Handlungsdruck).
- `HeyGen` — "2 months in": Werbung für Gratis-Session, ignorierbar.

Annahme: ruhiger Posteingang, nichts Geschäftskritisches offen.

## Projekte

**Auryx** — Plattform live auf VPS (Vercel ausgemustert). Sprint Deploy-Foundation Phase 0-5 abgeschlossen. Offen nur Phase 6+: CodeQL-Repo-Setting, Stripe 20→22 Bump, NEON-6 (alte DB droppen). Repo-Split de facto entschieden — Vercel gelöscht, `Auryx-Ai-LLC/auryx-website` ist produktive Source of Truth auf dem VPS.

**AIGG (Verein i. Gr.)** — Neon-DB-Trennung (2026-04-26) abgeschlossen, App live. AIGG-Workflows in n8n aktiv (Bestellungs-Routing, Vereinsbericht, Monatsbericht, AIGG-EXP-Logger). Branch-Audit `austria-imperial-website` am 2026-05-22: kein Risiko, 14 gemergte Karteileichen-Branches zum Löschen, CodeQL-Fail = deaktiviertes Repo-Setting (kein echter Befund). Siehe `AIGG-Branch-CodeQL-Befund-2026-05-22.md`.

**jarvis-voice-assistant** — keine Aktivität seit ~14.04. seit über einem Monat unangetastet; Annahme: bewusst pausiert.

## Vorschläge

1. **Code Scanning im AIGG-Repo aktivieren** (Sicherheit): in den GitHub-Repo-Settings Code Scanning einschalten — danach läuft der CodeQL-Workflow wieder grün. Manueller UI-Schritt, Details in `AIGG-Branch-CodeQL-Befund-2026-05-22.md`.
2. **AIGG-Branch-Cleanup** (Hygiene): 14 gemergte Branches löschen, veraltete Dependabot-PRs schließen, aktuelle Dependabot-Patches (next 16.2.6, next-intl 4.9.2) mergen. Befehle liegen im Befund-Dokument bereit.
3. **BugOps-Board reaktivieren**: leeres `BugOps-Board-2026-05-22.md` anlegen, damit neue Bugs sofort erfasst werden statt verloren zu gehen.
