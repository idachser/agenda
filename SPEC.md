# Backlog-System für Claude – Projektbeschreibung

## Ziel

Ein eigenes Backlog-System, in das Claude Projekte, Features, Ideen und Bugs speichert, sowohl aus der Claude-Chat-App (claude.ai, iOS) als auch aus Claude Code. Dazu gibt es ein Web-Interface im Kanban-Stil, das alle Projekte und die laufende Arbeit zeigt.

Typischer Ablauf:
1. Im Chat oder in Claude Code wird eine Idee oder ein Feature besprochen.
2. Ich sage „speicher das ins Backlog“.
3. Claude ruft ein MCP-Tool auf und legt einen Eintrag an. Gespeichert werden Titel, eine Zusammenfassung mit dem Kontext *warum* und das Projekt.
4. Im Web-Interface sehe ich alle Einträge als Kanban-Board und kann sie verschieben, bearbeiten und abschließen.
5. Später kann Claude Code Einträge lesen („was steht im Backlog für Projekt X?“) und ihren Status aktualisieren.

## Scope

### Phase 1 – MVP
- Django-Backend mit Datenmodell (Projekte, Einträge, Notizen)
- MCP-Server (Remote, Streamable HTTP), der aus Claude Code **und** als Custom Connector aus der Chat-App erreichbar ist
- Kanban-Board als Web-UI mit Drag & Drop zwischen den Status-Spalten
- Authentifizierung für UI und MCP
- Deployment auf meinem eigenen Server

### Phase 2 – später, nicht jetzt bauen
- Das Interface wird zum **ACP-Client** (Agent Client Protocol, https://agentclientprotocol.com) und kann Claude Code für ein Ticket starten. Fortschritt, Diffs und Rückfragen erscheinen auf der Karte, wie bei „Running“ / „wartet auf dich“.
- Für Phase 2 schon jetzt mitdenken: Das Datenmodell sollte Felder für laufende Agent-Sessions vorsehen oder leicht erweiterbar sein.

Abgrenzung: **MCP** = der Agent nutzt Tools (Claude speichert ins Backlog). **ACP** = die UI steuert einen Agenten. Phase 1 braucht nur MCP.

## Tech-Stack

- **Python / Django** (ich kenne Django gut)
- **Datenbank:** SQLite für den Start, später optional Postgres
- **MCP:** offizielles Python-SDK (`mcp`, FastMCP), Transport Streamable HTTP
- **UI:** Django-Templates + HTMX + SortableJS (kein React-SPA)
- **Deployment:** eigener Server (Linux), nginx als Reverse Proxy, HTTPS

Offene Entscheidung: Läuft der MCP-Server im selben Django-Prozess (ASGI) oder als separater kleiner Prozess, der das Django-ORM nutzt (`django.setup()`)? Claude Code soll beide Varianten kurz abwägen und dann eine wählen.

## Datenmodell (Entwurf)

**Project**
- `name`, `slug` (eindeutig, z. B. `django-blog`)
- `description`
- `color` (für die farbigen Streifen im Board)
- `archived` (bool)
- `created_at`, `updated_at`

**Item**
- `project` (FK)
- `key` (lesbare ID pro Projekt, z. B. `BLOG-12`)
- `title`
- `summary` (Kontext: warum, was wurde besprochen, Entscheidungen)
- `type`: `idea` | `feature` | `bug` | `task`
- `status`: `backlog` | `ready` | `running` | `review` | `done`
- `priority` (optional, z. B. 1–3)
- `waiting_for_me` (bool, „wartet auf dich“)
- `source`: `chat` | `claude_code` | `ui`
- `source_ref` (optional: Session-Link, Repo, Branch)
- `position` (Reihenfolge innerhalb einer Spalte)
- `created_at`, `updated_at`, `done_at`

**Note**
- `item` (FK)
- `text`
- `author`: `me` | `claude`
- `created_at`

## MCP-Tools

| Tool | Zweck |
|---|---|
| `list_projects()` | Alle aktiven Projekte mit Slug |
| `create_project(name, description)` | Neues Projekt anlegen |
| `add_item(project, title, summary, type, priority?, source?, source_ref?)` | Neuer Eintrag, Status `backlog` |
| `list_items(project?, status?, type?)` | Einträge filtern |
| `search_items(query)` | Volltextsuche in Titel und Summary (gegen Duplikate) |
| `get_item(key)` | Eintrag mit allen Notizen |
| `update_item(key, status?, title?, summary?, priority?, waiting_for_me?)` | Eintrag ändern |
| `add_note(key, text)` | Notiz bzw. Fortschritt anhängen |

Anforderungen an die Tools:
- Gute Tool-Beschreibungen schreiben, denn Claude entscheidet anhand der Beschreibung, wann es ein Tool nutzt.
- `add_item` soll Claude in der Beschreibung bitten, vorher `search_items` zu nutzen, um Duplikate zu vermeiden.
- `summary` muss genug Kontext enthalten, damit der Eintrag in zwei Wochen noch verständlich ist.
- Rückgaben kompakt halten (Key, Titel, Status), Details nur über `get_item`.

## Web-UI

- Board mit fünf Spalten: Backlog, Ready, Running, Review, Done, jeweils mit Zähler
- Linke Sidebar: „Wartet auf dich“ (Einträge mit `waiting_for_me`), Liste der Projekte, „Alle Projekte“
- Karten: Projektfarbe als Streifen, Key, Titel, Typ-Icon, Quelle (Chat / Claude Code)
- Drag & Drop zwischen Spalten (SortableJS → HTMX-Request speichert Status und Position)
- Klick auf eine Karte öffnet eine Detailansicht: Summary, Notizen, Bearbeiten
- Done-Spalte zeigt nur die letzten N Einträge, Rest über „mehr“
- Schnelles Anlegen über einen „+“-Button
- Funktioniert auch auf dem Handy (responsive, Spalten horizontal scrollbar)

## Sicherheit

Der Server ist öffentlich erreichbar, deshalb von Anfang an:
- UI nur mit Login (Django-Auth, nur mein Account)
- MCP-Endpunkt nie ohne Auth
  - Claude Code: Bearer-Token im Header reicht
  - Custom Connector in der Chat-App: OAuth (MCP-Auth-Spezifikation); prüfen, was minimal nötig ist
- Secrets nur über Umgebungsvariablen, nicht im Repo
- HTTPS, DEBUG aus, `ALLOWED_HOSTS` gesetzt

## Integration

- **Claude Code:** MCP-Server per `claude mcp add --transport http ...` hinzufügen. In der globalen `CLAUDE.md` vermerken: „Ideen, Features und TODOs, die wir besprechen, auf Nachfrage über das Backlog-MCP speichern.“
- **Chat-App:** als Custom Connector mit der öffentlichen URL hinzufügen.

## Erste Schritte für Claude Code

1. Projektstruktur anlegen (Django-Projekt, App `backlog`, `pyproject.toml` / requirements, `.env.example`)
2. Modelle + Migrationen + Django-Admin
3. MCP-Server mit den Tools oben, lokal mit dem MCP Inspector testen
4. Bearer-Token-Auth für MCP, dann lokal in Claude Code einbinden und testen
5. Kanban-UI (Board, Drag & Drop, Detailansicht)
6. Tests (Modelle, Tool-Funktionen)
7. Deployment + HTTPS, danach OAuth für den Chat-Connector

Bitte in kleinen Schritten arbeiten und nach jedem Schritt kurz zusammenfassen, was gemacht wurde.
