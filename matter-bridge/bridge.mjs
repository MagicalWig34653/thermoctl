import { Endpoint } from '@matter/main';
import { ThermostatDevice } from '@matter/main/devices/thermostat';
import { ThermostatServer } from '@matter/main/behaviors/thermostat';
import { BridgedDeviceBasicInformationServer } from '@matter/main/behaviors/bridged-device-basic-information';
import { Thermostat } from '@matter/main/clusters/thermostat';
import { hasRemoteActor } from '@matter/protocol';
import { Status, StatusResponse, StatusResponseError } from '@matter/types';

const { Off, Heat } = Thermostat.SystemMode;
const thermostatId = Thermostat.Cluster.id;
const modeAttribute = String(Thermostat.Cluster.attributes.systemMode.id);
const targetAttribute = String(Thermostat.Cluster.attributes.occupiedHeatingSetpoint.id);
// Ohne gueltigen, frischen Sollwert und Modus gibt es nichts Verlaessliches anzuzeigen:
// die Zone gilt als nicht erreichbar. Istwert und Heizbedarf duerfen einzeln ausfallen
// (Fuehlerausfall: thermoctl veroeffentlicht dann keinen Istwert) -- die Kachel zeigt
// dann "keine Temperatur" statt "keine Antwort", und Aus/Heizen bleibt bedienbar.
const requiredStates = ['setpoint', 'operating_mode'];
export const thermostatStates = ['current_temperature', ...requiredStates, 'would_heat', 'override_active'];
const debounceMs = 200;
const reconcileMs = 500;
// Frist nach dem Wechsel Aus -> Heizen, in der ein unveraenderter Sollwert als Mitschreiben des
// Controllers gilt und nicht als Wunsch (sonst entstuende eine befristete Uebersteuerung).
const modeEchoMs = 2000;

const backends = new WeakMap();

export function parseState(key, payload, { minSetpoint, maxSetpoint }) {
    if (!Buffer.isBuffer(payload) || payload.length === 0 || payload.length > 24) return null;
    // latin1 maps every byte directly. Non-ASCII never matches the allowlist.
    const value = payload.toString('latin1');
    switch (key) {
        case 'operating_mode':
            if (value === 'off') return Off;
            return value === 'manual' || value === 'auto' ? Heat : null;
        case 'would_heat':
        case 'override_active':
            return value === 'true' ? true : value === 'false' ? false : null;
        case 'outdoor_temperature': {
            // Messung wird von thermoctl mit drei Nachkommastellen veröffentlicht.
            if (!/^-?\d{1,3}(?:\.\d{1,3})?$/.test(value)) return null;
            const millis = Math.round(Number(value) * 1000);
            if (millis < -273150 || millis > 327670) return null;
            return Math.sign(millis) * Math.round(Math.abs(millis) / 10);
        }
        case 'current_temperature': {
            if (!/^-?\d{1,3}(?:\.\d{1,2})?$/.test(value)) return null;
            const measured = Math.round(Number(value) * 100);
            return measured >= -27315 && measured <= 32767 ? measured : null;
        }
        case 'setpoint': {
            if (!/^-?\d{1,2}(?:\.\d)?$/.test(value)) return null;
            const target = Math.round(Number(value) * 100);
            return target >= minSetpoint && target <= maxSetpoint ? target : null;
        }
    }
}

function afterCommit(transaction, backend, endpoint, attribute, value, relative = false) {
    // Matter.js can accept an assignment without changing the stored value.
    // An explicit Heat in manual or a repeat of the current target still carries intent.
    transaction.addParticipants({
        toString: () => `MQTT zone ${backend.id} attribute ${attribute}`,
        postCommit: () => backend.command(endpoint, attribute, value, relative),
    });
}

class Heating extends ThermostatServer.with('Heating') {
    setpointRaiseLower({ mode, amount }) {
        if (mode !== Thermostat.SetpointRaiseLowerMode.Heat) {
            throw new StatusResponse.InvalidCommandError('Nur Heizen ist verfügbar');
        }
        const backend = backends.get(this.endpoint);
        const target = this.state.occupiedHeatingSetpoint + amount * 10;
        backend.validate(targetAttribute, target);
        this.state.occupiedHeatingSetpoint = target;
        afterCommit(this.context.transaction, backend, this.endpoint, targetAttribute, target, true);
    }
}

const thermostat = ThermostatDevice.with(Heating, BridgedDeviceBasicInformationServer);

function guardWrites(node, endpoint, backend) {
    // This protocol hook runs after Matter's ACL checks and before its transactional write.
    // $Changing/$Changed alone omit writes whose value equals the existing attribute.
    const cluster = node.protocol[endpoint.number][thermostatId];
    const open = cluster.openForWrite.bind(cluster);
    cluster.openForWrite = async session => {
        const state = await open(session);
        if (!hasRemoteActor(session)) return state;
        return new Proxy(state, {
            set(target, attribute, value) {
                backend.validate(attribute, value);
                const written = Reflect.set(target, attribute, value);
                if (written) afterCommit(session.transaction, backend, endpoint, attribute, value);
                return written;
            },
        });
    };
}

export class ZoneBackend {
    #endpoint;
    #config;
    #publish;
    #log;
    #cache = new Map();
    #expiry;
    #debounce;
    #fallback;
    #modeTimer;
    #syncing;
    #dirty = false;
    #modeRequested;
    #heatUntil;
    #offSentAt;
    #offUnacked = 0;
    #switchedOn;
    #announced;

    constructor(id, config, publish, log) {
        this.id = id;
        this.#config = config;
        this.#publish = publish;
        this.#log = log;
    }

    value(key, now = performance.now()) {
        const entry = this.#cache.get(key);
        return entry && now - entry.at < this.#config.maxAgeMs ? entry.value : null;
    }

    reachableAt(now) {
        return requiredStates.every(key => this.value(key, now) !== null);
    }

    get reachable() {
        return this.reachableAt();
    }

    expiresAt(keys, now) {
        return Math.min(...keys.map(key => this.#cache.get(key))
            .filter(entry => entry && entry.value !== null)
            .map(entry => entry.at + this.#config.maxAgeMs).filter(at => at > now));
    }

    get reachabilityStates() {
        return requiredStates;
    }

    attach(endpoint) {
        this.#endpoint = endpoint;
        this.#sync();
    }

    #canSetpoint() {
        // Ein noch unbestaetigter Matter-Moduswunsch geht vor dem zuletzt gemeldeten Modus,
        // damit "Heizen" und gleich danach ein Sollwert funktioniert und "Aus" sofort sperrt.
        // Nach "Heizen" bleibt ein Sollwert bis reconcileMs erlaubt, auch wenn der Wunsch schon als bestaetigt
        // galt: Ein Zustand von vor dem Befehl ("auto" vor Aus -> Heizen) sieht aus wie die Bestaetigung, und
        // die danach eintreffende alte "off"-Quittung wuerde sonst den angenommenen Sollwert verwerfen.
        const mode = this.#modeRequested ?? this.value('operating_mode');
        return this.reachable && (mode === Heat || performance.now() < (this.#heatUntil ?? 0));
    }

    // Die Quittung eines eigenen "Aus" kann bis zu zwei Abgleichfristen nach dem Senden eintreffen, auch nach
    // einem inzwischen gesendeten "Heizen". Jede Quittung verbraucht genau einen unquittierten Befehl.
    // Abwaegung: Ein fremdes "off" direkt nach einem eigenen "Aus" ist von dessen Quittung nicht zu
    // unterscheiden (gilt als Quittung); ein altes, nach "Heizen" wiederholtes "off" aus einer schon auf Aus
    // stehenden Zone (kein eigenes "Aus" unterwegs) gilt als fremdes und beendet die Frist. Dasselbe gilt fuer
    // das "off" aus einem Regelzyklus von thermoctl, das knapp vor der Verarbeitung von "Heizen" veroeffentlicht
    // wurde: Der Sollwert wird dann abgelehnt (harmlos), das folgende "auto" stellt die Anzeige richtig.
    #takeOwnOffAck() {
        if (this.#offSentAt === undefined || performance.now() - this.#offSentAt >= 2 * reconcileMs) {
            this.#offUnacked = 0;
        }
        if (this.#offUnacked === 0) return false;
        this.#offUnacked -= 1;
        return true;
    }

    validate(attribute, value) {
        if (attribute !== modeAttribute && attribute !== targetAttribute) {
            throw new StatusResponse.UnsupportedWriteError('Dieses Thermostat-Attribut ist fest vorgegeben');
        }
        if (!this.#endpoint || !this.reachable) throw new StatusResponse.InvalidInStateError('Aktueller MQTT-Zustand fehlt');
        if (attribute === modeAttribute && value !== Off && value !== Heat) {
            throw StatusResponseError.create(Status.ConstraintError, 'Nur Aus und Heizen sind zulässig');
        }
        if (attribute === targetAttribute) {
            if (!this.#canSetpoint()) throw new StatusResponse.InvalidInStateError('Zone steht auf Aus');
            if (!Number.isInteger(value) || value % 10 || value < this.#config.minSetpoint
                || value > this.#config.maxSetpoint) {
                throw StatusResponseError.create(Status.ConstraintError, 'Sollwert muss auf einem erlaubten Zehntelgrad liegen');
            }
        }
    }

    receive(key, payload) {
        const value = parseState(key, payload, this.#config);
        // Nur die passende Bestaetigung erledigt den Moduswunsch. Ein abweichender Modus kann die
        // verspaetete Bestaetigung eines frueheren Befehls sein ("off" nach Aus -> Heizen); er verwirft
        // den Wunsch nicht. Lehnt thermoctl ab, laeuft der Wunsch nach reconcileMs ohnehin ab.
        if (key === 'operating_mode' && value === Off && this.#takeOwnOffAck()) {
            // Quittung eines eigenen "Aus": verbraucht genau einen unquittierten Befehl und aendert sonst nichts.
            if (value === this.#modeRequested) {
                this.#modeRequested = undefined;
                clearTimeout(this.#modeTimer);
            }
        } else if (key === 'operating_mode' && value === this.#modeRequested) {
            this.#modeRequested = undefined;
            clearTimeout(this.#modeTimer);
        } else if (key === 'operating_mode' && value === Off) {
            // Ein "off", das nicht die Quittung eines eigenen "Aus" sein kann, kommt von aussen (Weboberflaeche,
            // API, Home Assistant): Der Nutzer hat "Heizen" gewaehlt, aber thermoctl steht nun auf Aus. Die Frist
            // nach "Heizen" endet sofort; sonst wuerde ein Sollwert darin als Uebersteuerung gespeichert, die beim
            // naechsten Einschalten greift (und im Automatikbetrieb einen Frostschutz-Sollwert verdraengt).
            this.#modeRequested = undefined;
            this.#heatUntil = undefined;
            clearTimeout(this.#modeTimer);
        }
        const previous = this.#cache.get(key);
        if (value === null && previous?.value !== null) {
            // Nie den Inhalt loggen: er ist beliebig gross und beliebig geformt.
            this.#log.warning(`Zone ${this.id}: ungültiger Wert für ${key} (${Buffer.byteLength(payload)} Bytes) verworfen`);
        }
        this.#cache.set(key, { value, at: performance.now() });
        if (!this.#canSetpoint()) {
            clearTimeout(this.#debounce);
            this.#debounce = undefined;
        }
        if (key !== 'override_active') this.#sync();
    }

    reset() {
        this.#cache.clear();
        this.#cancelCommands();
        this.#sync();
    }

    command(endpoint, attribute, value, relative) {
        if (this.#endpoint !== endpoint) return;
        if (attribute === modeAttribute) {
            this.#sendMode(value);
            return;
        }
        // Ein relativer Schritt (SetpointRaiseLower) ist immer ein ausdruecklicher Wunsch.
        if (!relative && this.#isEcho(value)) {
            this.#sync();
            return;
        }
        // Apple Home schreibt je Rad-Schritt einen Wert. Ohne Entprellung wuerde jeder Zwischenwert
        // eine eigene befristete Uebersteuerung in thermoctl erzeugen (Audit, Schaltlogik).
        // Letzter Wert gewinnt; 200 ms sind laenger als ein Radschritt, kuerzer als eine Rueckmeldung.
        clearTimeout(this.#debounce);
        this.#debounce = setTimeout(() => {
            this.#debounce = undefined;
            if (this.#canSetpoint()) this.#send('temporary_setpoint', String(value / 100));
            else this.#sync();
        }, debounceMs);
    }

    // Mitgeschrieben ist der Sollwert, der beim Einschalten angezeigt wurde -- auch hinter einem gerade
    // gewaehlten Wert -- oder der inzwischen gemeldete, solange kein anderer Wert wartet (sonst ist das
    // Zurueckdrehen eine Bedienung). Die Frist gilt auch ueber eine Wiederverbindung hinweg.
    #isEcho(value) {
        if (this.#switchedOn === undefined || performance.now() >= this.#switchedOn.until) return false;
        return value === this.#switchedOn.setpoint
            || (this.#debounce === undefined && value === this.value('setpoint'));
    }

    #sendMode(value) {
        if (value === Off) {
            clearTimeout(this.#debounce);
            this.#debounce = undefined;
            this.#switchedOn = undefined;
            this.#heatUntil = undefined;
        }
        if (!this.reachable) {
            this.#sync();
            return;
        }
        if (value === Heat && (this.#modeRequested ?? this.value('operating_mode')) === Off) {
            this.#switchedOn = { setpoint: this.value('setpoint'), until: performance.now() + modeEchoMs };
        }
        this.#modeRequested = value;
        if (value === Off) {
            this.#offSentAt = performance.now();
            this.#offUnacked += 1;
        }
        if (value === Heat) this.#heatUntil = performance.now() + reconcileMs;
        this.#send('operating_mode', value === Off ? 'off' : 'auto');
        // Eigener Timer: Ein Sollwert-Send ersetzt den Abgleich-Timer (#fallback). Haengt das Zuruecksetzen
        // des Moduswunsches daran, bleibt er bei "Heizen" und Radschritt innerhalb von 500 ms ewig stehen,
        // und die Bridge nimmt weiter Sollwerte an, obwohl thermoctl "off" meldet.
        clearTimeout(this.#modeTimer);
        this.#modeTimer = setTimeout(() => {
            this.#modeRequested = undefined;
            this.#sync();
        }, reconcileMs);
    }

    #send(command, payload) {
        this.#publish(command, payload);
        clearTimeout(this.#fallback);
        // Es gibt keine fachliche Quittung. Nach reconcileMs gilt wieder der zuletzt empfangene
        // Zustand -- ein abgelehntes Rad springt so zurueck, ein angenommenes ist laengst bestaetigt.
        this.#fallback = setTimeout(() => {
            this.#sync();
        }, reconcileMs);
    }

    #sync() {
        if (!this.#endpoint) return;
        this.#dirty = true;
        if (this.#syncing) return;
        this.#syncing = Promise.resolve().then(async () => {
            while (this.#dirty && this.#endpoint) {
                this.#dirty = false;
                const now = performance.now();
                clearTimeout(this.#expiry);
                const next = this.expiresAt(thermostatStates, now);
                if (Number.isFinite(next)) this.#expiry = setTimeout(() => this.#sync(), Math.max(1, Math.ceil(next - now)));
                const reachable = this.reachableAt(now);
                if (reachable !== this.#announced) {
                    this.#announced = reachable;
                    this.#log.info(`Zone ${this.id}: ${reachable ? 'erreichbar' : 'nicht erreichbar'}`);
                }
                await this.#endpoint.set({
                    bridgedDeviceBasicInformation: { reachable },
                    thermostat: {
                        localTemperature: reachable ? this.value('current_temperature', now) : null,
                        thermostatRunningState: { heat: reachable && this.value('would_heat', now) === true },
                        ...(reachable ? {
                            // Waehrend ein Rad gedreht wird, gehoert der Wert dem Nutzer.
                            ...(this.#debounce ? {} : { occupiedHeatingSetpoint: this.value('setpoint', now) }),
                            systemMode: this.value('operating_mode', now),
                        } : {}),
                    },
                });
            }
        }).catch(() => {
            this.#log.warning(`Zustandsabgleich für Zone ${this.id} fehlgeschlagen`);
        }).finally(() => {
            this.#syncing = undefined;
            if (this.#dirty) this.#sync();
        });
    }

    #cancelCommands() {
        this.#modeRequested = undefined;
        this.#heatUntil = undefined;
        this.#offSentAt = undefined;
        this.#offUnacked = 0;
        clearTimeout(this.#debounce);
        clearTimeout(this.#fallback);
        clearTimeout(this.#modeTimer);
        this.#debounce = undefined;
    }

    async detach() {
        this.#endpoint = undefined;
        this.#cancelCommands();
        clearTimeout(this.#expiry);
        await this.#syncing;
    }
}

export async function attachThermostat(node, aggregator, config, { key, number }, name, backend, information) {
    const endpoint = await aggregator.add(new Endpoint(thermostat, {
        id: key,
        number,
        bridgedDeviceBasicInformation: { ...information, nodeLabel: name, uniqueId: key, reachable: false },
        thermostat: {
            controlSequenceOfOperation: Thermostat.ControlSequenceOfOperation.HeatingOnly,
            absMinHeatSetpointLimit: config.minSetpoint,
            absMaxHeatSetpointLimit: config.maxSetpoint,
            minHeatSetpointLimit: config.minSetpoint,
            maxHeatSetpointLimit: config.maxSetpoint,
            localTemperature: null,
            systemMode: Off,
            occupiedHeatingSetpoint: Math.max(config.minSetpoint, Math.min(2100, config.maxSetpoint)),
            thermostatRunningState: { heat: false },
        },
    }));
    backends.set(endpoint, backend);
    guardWrites(node, endpoint, backend);
    await endpoint.set({ bridgedDeviceBasicInformation: { nodeLabel: name, reachable: false } });
    backend.attach(endpoint);
    return endpoint;
}
