# Reichweite: `get_session` committete erst nach der Antwort (Karte BBC553A5)

**Befund.** FastAPI führt den Code hinter `yield` einer Abhängigkeit seit 0.118 standardmäßig
erst aus, *nachdem* die Antwort gesendet ist (`scope="request"`). `get_session` committet
dort. Ein Schreibendpunkt meldete also 200, bevor gespeichert war; scheiterte der Commit
(Datenbank weg, Sperre, Verbindungsabbruch), sah der Client Erfolg, die Änderung ging verloren,
und ein Nachladen direkt nach dem Schreiben konnte den alten Stand lesen. Die Testfixtures
übersteuern `get_session` und haben das nie gesehen.

**Messung** (alle Endpunkte mit `get_session` direkt oder über eine Abhängigkeit; erzeugt
durch Durchlauf von `alle_api_routen(create_app())`, Stand vor dem Fix: alle `scope=request`):

| Modul | Endpunkte | schreibend | async | ORM-Rückgabe (response_model) | scope=function |
|---|---|---|---|---|---|
| kiosk_api | 4 | 3 | 4 | 0 | 4 |
| kiosk_views | 1 | 0 | 1 | 0 | 1 |
| oauth_views | 2 | 1 | 2 | 0 | 2 |
| passkey_views | 4 | 4 | 4 | 0 | 4 |
| routes | 41 | 23 | 0 | 4 | 41 |
| ui_api | 3 | 2 | 1 | 0 | 3 |
| ui_api_access | 24 | 17 | 1 | 0 | 24 |
| ui_api_auth | 2 | 1 | 0 | 0 | 2 |
| ui_api_dashboard | 3 | 2 | 0 | 0 | 3 |
| ui_api_dashboard_admin | 10 | 6 | 0 | 0 | 10 |
| ui_api_devices | 23 | 13 | 1 | 0 | 23 |
| ui_api_map_layout | 5 | 4 | 0 | 0 | 5 |
| ui_api_operations | 20 | 14 | 2 | 0 | 20 |
| ui_api_reports | 9 | 1 | 0 | 0 | 9 |
| ui_api_rooms | 10 | 8 | 0 | 0 | 10 |
| ui_api_schedule | 25 | 20 | 0 | 0 | 25 |
| ui_api_zones | 9 | 4 | 1 | 0 | 9 |
| **Summe** | 195 | 123 | 17 | 4 | 195 |

- Die 142 Schreibstellen `Depends(get_session)` im Quelltext ergeben 195 Endpunkte, weil
  `Sess`-Aliasse und `_principal`/`current_principal` die Sitzung mitbringen.
- 123 davon schreiben (POST/PUT/PATCH/DELETE); aber auch bei GET schreibt Auth (`last_seen_at`).
- **ORM-Objekte nach dem Commit serialisiert:** nur 4 Endpunkte in `api/routes.py`
  (`GET/POST/PUT /zones…`, `POST /modes`; `response_model` mit `from_attributes`). Alle
  anderen geben Wörterbücher, Pydantic-Modelle oder fertige Antworten zurück. FastAPI
  serialisiert bei `scope="function"` innerhalb des Bereichs (belegt durch den PUT-Test).
- MCP, Regelkreis und Hintergrunddienste benutzen `get_session` nicht (eigene `session_scope`).

**Fix.** `Depends(get_session, scope="function")` an allen Stellen; Begründung in
`docs/entscheidungen.md`. Tests: `tests/test_session_commit_before_response.py`.
