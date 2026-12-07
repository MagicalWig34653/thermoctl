# U7: roter Lauf ohne Umsetzung (nachgereicht 06.12. 03:39, Abnahme f-31039509, Befund B3)

```
Stand ohne Umsetzung: origin/main ce89c7d6, Testdateien aus 3345bf99
## Backend
FAILED tests/test_controller_channel_targets.py::test_common_fields_have_everyday_names[local_temperature-Gemessene Temperatur]
FAILED tests/test_controller_channel_targets.py::test_common_fields_have_everyday_names[local_temperature_calibration-Temperatur-Korrektur]
FAILED tests/test_controller_channel_targets.py::test_common_fields_have_everyday_names[current_heating_setpoint-Heiz-Sollwert]
FAILED tests/test_controller_channel_targets.py::test_common_fields_have_everyday_names[system_mode-Betriebsart]
FAILED tests/test_controller_channel_targets.py::test_common_fields_have_everyday_names[humidity-Luftfeuchtigkeit]
FAILED tests/test_controller_channel_targets.py::test_common_fields_have_everyday_names[battery-Batteriestand]
FAILED tests/test_controller_channel_targets.py::test_common_fields_have_everyday_names[linkquality-Funkqualit\xe4t]
FAILED tests/test_controller_channel_targets.py::test_common_fields_have_everyday_names[child_lock-Kindersicherung]
## Frontend-Unit
SyntaxError: The requested module '../src/lib/devices/channel-draft' does not provide an export named 'plainNumber'
ℹ pass 0
ℹ fail 1
## E2E
E       AssertionError: Locator expected to contain text 'Temperatur-Korrektur'
E       Actual value: Wandregler Wohnzimmer Räume: Wohnzimmer Was ankommt Gerätefeld „local_temperature_calibration“· numeric (K) Feldname am Gerät: local_temperature_calibration Letzter Wert:0 K · vo
browser_tests/test_controller_everyday_names.py:84: AssertionError
E       AssertionError: Locator expected to contain text 'Temperatur-Korrektur'
E       Actual value: Wandregler Wohnzimmer Räume: Wohnzimmer Was ankommt Gerätefeld „local_temperature_calibration“· numeric (K) Feldname am Gerät: local_temperature_calibration Letzter Wert:0 K · vo
browser_tests/test_controller_everyday_names.py:84: AssertionError
E       AssertionError: Locator expected to contain text 'Temperatur-Korrektur'
E       Actual value: Wandregler Wohnzimmer Räume: Wohnzimmer Was ankommt Gerätefeld „local_temperature_calibration“· numeric (K) Feldname am Gerät: local_temperature_calibration Letzter Wert:0 K · vo
browser_tests/test_controller_everyday_names.py:84: AssertionError
E       AssertionError: Locator expected to contain text 'Temperatur-Korrektur'
E       Actual value: Wandregler Wohnzimmer Räume: Wohnzimmer Was ankommt Gerätefeld „local_temperature_calibration“· numeric (K) Feldname am Gerät: local_temperature_calibration Letzter Wert:0 K · vo
browser_tests/test_controller_everyday_names.py:84: AssertionError
FAILED browser_tests/test_controller_everyday_names.py::test_the_page_speaks_everyday_german[light-1280]
FAILED browser_tests/test_controller_everyday_names.py::test_the_page_speaks_everyday_german[dark-1280]
FAILED browser_tests/test_controller_everyday_names.py::test_the_page_speaks_everyday_german[light-390]
FAILED browser_tests/test_controller_everyday_names.py::test_the_page_speaks_everyday_german[dark-390]
4 failed, 1 warning in 34.68s
```

Nachforderung B1/B4/B5/B9: Test-Commit 25a0eed7 liegt vor der Umsetzung (dort 4 Backend-Tests rot).
