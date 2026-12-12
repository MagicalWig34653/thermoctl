# Mutationsnachmessung 2026-12-12 (Karte 9DA046F3)

Cosmic Ray 8.9.0, Operatorfilter der jeweiligen Konfiguration, kein `INCOMPETENT`. Jeder Teillauf in
einer eigenen Kopie; Quelldateien im Worktree unverändert. Rohdaten lagen unter `/tmp/k1mut2/`.

## `domain/schedule.py`

Nachgefahren wurden die 794 Überlebenden und 5 Zeitüberschreitungen des gültigen Laufs mit dem kleinen
Testbefehl (die übrigen 2979 waren schon an Tests gescheitert; Tests kamen seither nur hinzu).
Unveränderter Code: 35 s (Last 14), 51 s (Last 285); Grenze 300 s.

| Stufe | an rotem Test gescheitert | Zeitüberschreitung | überlebt |
|---|---:|---:|---:|
| erweiterter Testbefehl | 602 | 4 | 193 |
| mit neuen Tests (`test_domain_schedule.py`) | 724 | 4 | 71 |

Die 4 Zeitüberschreitungen (`:1718`, `:1732` zweimal, `:1734`) sind echte Endlosschleifen: der
Vorschau-Zeiger rückt nicht mehr vor.

Die 71 Überlebenden, alle gleichwertig (Zeile × Anzahl):

- Schlüsselwort-Marker `*` → `/`, alle Aufrufer benutzen Namen: `:218 :304 :374 :484 :519 :546 :572 :594
  :743 :791 :873 :949 :984 :1010 :1156 :1234 :1306 :1916`.
- `frozen=True` → `False`, niemand schreibt in diese Werte: `:42 :1627 :1850`.
- SQL: `&` → `*`/`/` auf Wahrheitswerten liefert in `WHERE` dasselbe wie AND: `:195×2 :199×2 :209×2`.
- Ränder, die direkt danach wieder überschrieben oder wegnormalisiert werden: `:260`, `:266×2`, `:296`
  (1440 ergibt formatiert ohnehin „24:00“), `:322×2` (Ersatzwert bei vorhandenen Punkten unbenutzt),
  `:326×2`, `:333×2` (Quelltag auf sich selbst kopiert ist die Identität), `:339`, `:340×2`, `:351×2`.
- Verschiebung ist an der Stelle nie 0: `:631×2`, `:642×2`.
- Ersatzwert nur für den unmöglichen Fall „weder Temperatur noch Modus“: `:1478×2`.
- Sicherheitsdeckel gegen Endlosschleifen (`_MAX_FORECAST_SWITCHES`), in 24 h unerreichbar:
  `:1624×10 :1721×4 :1723×2`.
- Gleiche Grenze, gleiches Ergebnis: `:1697`, `:1729×2`, `:1732`, `:1734`.
- `+1 s` Rundungspuffer → 0 oder 2 s, Punkte liegen mindestens 1 min auseinander: `:1894×2`.

## Regelkette und `auth-*`

Ausgangspunkt je Modul ist die letzte frühere Messung. Gemessen wurden die seither geänderten Zeilen;
wo Tests des Moduls entfernt wurden, das ganze Modul (`device_assignment`, `switch_commands`,
`shadow_run`); die `auth-*`-Module ganz.

| Modul | Mutanten | überlebt, Testbefehl der Konfiguration | überlebt, alle importierenden Tests + neue Tests |
|---|---:|---:|---|
| `control_decision` | 266 | 5 | 0 |
| `pi_control` | 46 | 18 | 1: `:303` `*`-Marker |
| `device_assignment` | 174 | 39 | 7: 6 `*`-Marker, `:151` Zeilensperre (unter SQLite wirkungslos, nicht beobachtbar) |
| `self_regulating` | 24 | 10 | 0 |
| `statistics` | 53 | 8 | 2: `frozen` `:68 :76` |
| `switch_commands` | 65 | 4 | 4: SQL `&` → `*`/`/` (s. o.) `:75 :128` |
| `solar_setback` | 3 | 0 | – |
| `auth/csrf` | 3 | 0 | – |
| `auth/dependencies` | 44 | 14 | 6: `:68×2` Wiederholzahl 2/4, `:97×2` Kürzung des Logtextes, `:98` `break` (zweites Lesen nach der Schleife schreibt denselben Zeitstempel), `:170` `*`-Marker |
| `credentials/tokens` | 54 | 3 | 3: `:13×2` Schreibabstand 59/61 s (Stellwert), `:19` `*`-Marker |
| `credentials/passwords` | 8 | 0 | – |
| `credentials/secrets` | 17 | 1 | 1: `:9` (`9 // 2 == 8 // 2`) |
| `services/shadow_run` | 699 | 304 | **offen: nicht einzeln bewertet** (Lauf mit allen Tests rund 170 s je Mutant) |

Die alte Messung gilt weiter (kein Mutant auf geänderten Zeilen, keine Tests entfernt): `deviation`,
`pi_feedforward`, `emergency_actuator_plan`, `emergency_cycle`, `emergency_operation`, `emergency_prior`,
`temperature_source_health` (alle seit ihrer Messung höchstens Format-/Importzeilen geändert),
`room_temperature`.
Vergleichsstände: `2d939b5b` (Stufen 1-4), `9529c93c` (PI), `0ecea3ff` (Notbetrieb), `95e03fe0`
(Raumtemperatur).
