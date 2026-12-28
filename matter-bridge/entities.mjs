import { Endpoint } from '@matter/main';
import { AggregatorEndpoint } from '@matter/main/endpoints/aggregator';
import { ContactSensorDevice } from '@matter/main/devices/contact-sensor';
import { OnOffPlugInUnitDevice } from '@matter/main/devices/on-off-plug-in-unit';
import { TemperatureSensorDevice } from '@matter/main/devices/temperature-sensor';
import { BridgedDeviceBasicInformationServer } from '@matter/main/behaviors/bridged-device-basic-information';
import { OnOffServer } from '@matter/main/behaviors/on-off';
import { hasRemoteActor } from '@matter/protocol';
import { StatusResponse } from '@matter/types';
import { attachThermostat, parseState, thermostatStates, ZoneBackend } from './bridge.mjs';
import { parseFunctions, plantFunctions, zoneFunctions } from './function-config.mjs';
import { entityKey } from './storage.mjs';

const contact = ContactSensorDevice.with(BridgedDeviceBasicInformationServer);
const temperature = TemperatureSensorDevice.with(BridgedDeviceBasicInformationServer);
const boostControls = new WeakMap();
const reconcileMs = 500;

class BoostSwitch extends OnOffServer.with('Lighting') {
    on() { this.request(true); }
    off() { this.request(false); }
    toggle() { this.request(null); }

    offWithEffect() { this.off(); }
    onWithRecallGlobalScene() { this.on(); }

    onWithTimedOff({ onOffControl }) {
        // Die Dauer bestimmt thermoctl (nächste Schaltung). Matter startet keinen Timer.
        this.request(true, onOffControl.acceptOnlyWhenOn);
    }

    request(value, onlyWhenOn = false) {
        if (!hasRemoteActor(this.context)) return;
        const boost = boostControls.get(this.endpoint);
        const reported = boost?.reported();
        if (reported == null) throw new StatusResponse.InvalidInStateError('Aktueller MQTT-Zustand fehlt');
        if (onlyWhenOn && !reported) return;
        const desired = value ?? !reported;
        const generation = boost.generation;
        this.context.transaction.addParticipants({
            toString: () => 'MQTT Boost',
            postCommit: () => boost.request(desired, generation),
        });
    }
}

const boostDevice = OnOffPlugInUnitDevice.with(BoostSwitch, BridgedDeviceBasicInformationServer);

const specifications = {
    window_contact: { suffix: ' Fenster', topic: 'window_open_by_temperature', open: 'true', closed: 'false' },
    temperature: { suffix: ' Temperatur', topic: 'current_temperature', device: temperature },
    boost: { suffix: ' Boost', topic: 'override_active', device: boostDevice },
    sensor_fault: { suffix: ' Störung', topic: 'sensor_fault', open: 'ON', closed: 'OFF', transition: true },
    window_alarm: { suffix: ' Fensteralarm', topic: 'window_alarm', open: 'ON', closed: 'OFF', transition: true },
    outdoor_temperature: { name: 'Außentemperatur', topic: 'outdoor_temperature', device: temperature },
    armed: { name: 'Regelung nur zur Probe', topic: 'armed', open: 'false', closed: 'true' },
};

function label(name, suffix) {
    let result = '';
    const budget = 32 - Buffer.byteLength(suffix);
    for (const character of name) {
        if (Buffer.byteLength(result + character) > budget) break;
        result += character;
    }
    return result.trimEnd() + suffix;
}

function requestedEntities(config, functions, entries) {
    // Fehlt ein Raum in der vollständigen Freigabe, ist er etwa inzwischen gelöscht.
    const codesForZone = id => functions === null ? ['thermostat'] : (functions.zones[id] ?? []);
    return [
        ...config.zones.filter(({ id }) => entries.has(id)).flatMap(({ id, name }) => codesForZone(id).map(code => ({
            function: code, zoneId: id, name: code === 'thermostat' ? name : label(name, specifications[code].suffix),
        }))),
        ...(functions?.plant ?? []).map(code => ({ function: code, zoneId: null, name: specifications[code].name })),
    ];
}

class BoostControl {
    #context;
    #sync;
    #pending;
    #timer;
    generation = 0;

    constructor(context, sync) {
        this.#context = context;
        this.#sync = sync;
    }

    reported(now = performance.now()) {
        const { connected, backend } = this.#context;
        return connected() && backend.reachableAt(now) ? backend.value('override_active', now) : null;
    }

    value(now) {
        const reported = this.reported(now);
        if (reported === null) return null;
        return this.#pending && !this.#pending.expired ? this.#pending.desired : reported;
    }

    request(desired, generation) {
        const reported = this.reported();
        if (generation !== this.generation || reported === null || desired === reported || this.#pending !== undefined) return;
        const command = desired ? 'boost' : 'cancel_override';
        if (!this.#context.publish(command, command)) return;
        this.#pending = { desired, observed: false, expired: false };
        this.#timer = setTimeout(() => {
            // Anzeige zurücksetzen. Bis zu einer frischen Meldung keinen zweiten Befehl
            // auf Basis desselben alten Zustands senden.
            this.#pending.expired = true;
            if (this.#pending.observed) this.reset();
            this.#sync();
        }, reconcileMs);
        this.#sync();
    }

    observe() {
        const reported = this.reported();
        if (!this.#pending || reported === null) return;
        this.#pending.observed = true;
        if (reported === this.#pending.desired || this.#pending.expired) this.reset();
    }

    suspend() {
        ++this.generation;
    }

    reset() {
        this.suspend();
        this.#pending = undefined;
        clearTimeout(this.#timer);
    }
}

function observeEndpoint(endpoint, context, spec, boost, name, log) {
    const { topic, transition, device } = spec;
    const { backend, signals } = context;
    const scopedKeys = transition || boost ? backend.reachabilityStates : [];
    const signal = signals.get(topic);
    let timer;
    let syncing;
    let dirty = false;
    let closed = false;
    let previous;

    function sync() {
        if (closed) return;
        dirty = true;
        syncing ??= Promise.resolve().then(async () => {
            while (dirty && !closed) {
                dirty = false;
                clearTimeout(timer);
                const now = performance.now();
                const next = Math.min(
                    backend?.expiresAt(signal ? scopedKeys : [...scopedKeys, topic], now) ?? Infinity,
                    signal?.expiresAt(now) ?? Infinity,
                );
                if (Number.isFinite(next)) timer = setTimeout(sync, Math.max(1, Math.ceil(next - now)));
                const value = boost ? boost.value(now) : signal ? signal.value(now) : backend.value(topic, now);
                const reachable = transition ? backend.reachableAt(now) : value !== null;
                // Bei einem Kontakt bedeutet fehlende Aktualität nur „unerreichbar“.
                // Ein erfundener Schließvorgang könnte eine Automation auslösen.
                const displayed = !boost && device !== temperature ? value ?? previous?.value ?? true : value;
                if (previous?.reachable !== reachable || previous?.value !== displayed) {
                    const attributes = boost ? { onOff: { onOff: displayed ?? false } }
                        : device === temperature ? { temperatureMeasurement: { measuredValue: displayed } }
                            : { booleanState: { stateValue: displayed } };
                    const information = previous ? { reachable } : { nodeLabel: name, reachable };
                    await endpoint.set({ bridgedDeviceBasicInformation: information, ...attributes });
                    previous = { reachable, value: displayed };
                }
            }
        }).catch(() => {
            log.warning('Zustandsabgleich für Matter-Funktion fehlgeschlagen');
        }).finally(() => {
            syncing = undefined;
            if (dirty) sync();
        });
    }

    sync();
    return {
        ready: syncing,
        sync,
        async close() {
            closed = true;
            if (boost) {
                boostControls.delete(endpoint);
                boost.suspend();
            }
            clearTimeout(timer);
            await syncing;
        },
    };
}

function createSignal(spec, config) {
    const { transition, topic, open, closed } = spec;
    let entry;
    return {
        receive(payload) {
            const raw = payload.length <= 5 ? payload.toString('latin1') : undefined;
            const value = spec.device === temperature ? parseState(topic, payload, config)
                : raw === open ? false : raw === closed ? true : null;
            // Ungültige Alarmmeldungen heben einen bereits empfangenen Alarm nicht auf.
            if (!transition || value !== null) entry = { value, at: performance.now() };
        },
        reset() {
            if (!transition) entry = undefined;
        },
        expiresAt(now) {
            const deadline = entry?.at + config.maxAgeMs;
            return !transition && entry?.value != null && deadline > now ? deadline : Infinity;
        },
        value(now) {
            if (transition) return entry?.value ?? true;
            return this.expiresAt(now) < Infinity ? entry.value : null;
        },
    };
}

export async function attachEntities(node, config, storage, publish, connected, log, information) {
    const aggregator = await node.add(new Endpoint(AggregatorEndpoint, { id: 'zones', number: 1 }));
    const zones = new Map();
    const routes = new Map();
    const retained = new Set();
    const active = new Map();
    const contexts = new Map();
    let applied = storage.functions;
    let changes = Promise.resolve();

    function createContext(id, base, backend, specs) {
        const signals = new Map();
        const selected = new Set();
        const context = {
            backend, signals, selected, connected,
            publish: (command, payload) => publish(`${base}/command/${command}`, payload),
        };
        if (backend) context.boost = new BoostControl(context, () => context.boostRuntime?.sync());
        contexts.set(id, context);
        function route(key, receive, retain = false) {
            const path = `${base}/state/${key}`;
            routes.set(path, payload => {
                receive(payload);
                if (key === 'override_active') context.boost.observe();
                for (const device of selected) device.sync();
            });
            if (retain) retained.add(path);
        }
        for (const key of backend ? thermostatStates : []) route(key, payload => backend.receive(key, payload));
        for (const spec of specs) {
            if (thermostatStates.includes(spec.topic)) continue;
            const signal = createSignal(spec, config);
            signals.set(spec.topic, signal);
            route(spec.topic, payload => signal.receive(payload), spec.transition);
        }
    }

    const prefix = config.topicPrefix;
    for (const { id } of config.zones) {
        const base = `${prefix}/zones/${id}`;
        const backend = new ZoneBackend(id, config, (command, payload) => publish(`${base}/command/${command}`, payload), log);
        zones.set(id, { backend, endpoint: undefined });
        createContext(id, base, backend, Object.values(specifications).filter(spec => spec.suffix));
    }
    createContext(null, prefix, undefined, Object.values(specifications).filter(spec => spec.name));

    async function add(descriptor) {
        const { function: code, zoneId, name } = descriptor;
        const context = contexts.get(zoneId);
        if (code === 'thermostat') {
            const zone = zones.get(zoneId);
            const endpoint = await attachThermostat(node, aggregator, config, storage.entries.get(zoneId), name, zone.backend,
                information(code, zoneId));
            zone.endpoint = endpoint;
            return {
                endpoint,
                async close() {
                    await zone.backend.detach();
                    zone.endpoint = undefined;
                },
            };
        }

        const spec = specifications[code];
        const { key, number } = storage.entity(code, zoneId);
        const endpoint = new Endpoint(spec.device ?? contact, {
            id: key, number,
            bridgedDeviceBasicInformation: { ...information(code, zoneId), nodeLabel: name, uniqueId: key, reachable: false },
        });
        const boost = code === 'boost' ? context.boost : undefined;
        if (boost) boostControls.set(endpoint, boost);
        await aggregator.add(endpoint);
        const runtime = observeEndpoint(endpoint, context, spec, boost, name, log);
        context.selected.add(runtime);
        if (boost) context.boostRuntime = runtime;
        await runtime.ready;
        return {
            endpoint,
            async close() {
                context.selected.delete(runtime);
                if (boost) context.boostRuntime = undefined;
                await runtime.close();
            },
        };
    }

    async function reconcile(requested) {
        const target = new Map(requested.map(entry => [entityKey(entry.function, entry.zoneId), entry]));
        // Nummern vor der Veröffentlichung sichern; auch eine fehlgeschlagene Änderung darf sie nicht neu vergeben.
        await storage.reserveEntities(requested);
        for (const [key, { device }] of active) {
            if (target.has(key)) continue;
            await device.close();
            try {
                await device.endpoint.delete();
            } finally {
                active.delete(key);
            }
        }
        for (const [key, entry] of target) {
            if (!active.has(key)) active.set(key, { entry, device: await add(entry) });
        }
    }

    await reconcile(requestedEntities(config, applied, storage.entries));
    const topic = `${prefix}/matter/config`;
    retained.add(topic);
    routes.set(topic, payload => {
        const updated = parseFunctions(payload);
        if (!updated) {
            log.warning('Ungültige Matter-Funktionskonfiguration verworfen');
            return;
        }
        changes = changes.then(async () => {
            const changed = JSON.stringify(updated) !== JSON.stringify(applied);
            try {
                await storage.retireMissingZones(updated.zones);
                await reconcile(requestedEntities(config, updated, storage.entries));
                if (changed) {
                    await storage.saveFunctions(updated);
                    applied = updated;
                }
            } catch {
                log.warning('Matter-Funktionskonfiguration konnte nicht angewendet werden');
                await reconcile(requestedEntities(config, applied, storage.entries)).catch(() => {
                    log.warning('Vorherige Matter-Funktionskonfiguration konnte nicht vollständig wiederhergestellt werden');
                });
            }
        });
    });

    const codes = [...zoneFunctions, ...plantFunctions];
    const scopeOrder = new Map([...contexts.keys()].map((id, index) => [id, index]));
    return {
        aggregator, zones, routes, retained,
        entities: () => [...active.values()].map(({ entry }) => entry)
            .sort((a, b) => scopeOrder.get(a.zoneId) - scopeOrder.get(b.zoneId)
                || codes.indexOf(a.function) - codes.indexOf(b.function)),
        reset() {
            for (const { backend, boost, signals, selected } of contexts.values()) {
                backend?.reset();
                boost?.reset();
                for (const signal of signals.values()) signal.reset();
                for (const device of selected) device.sync();
            }
        },
        async close() {
            await changes;
            await Promise.all([...active.values()].map(({ device }) => device.close()));
            for (const { boost } of contexts.values()) boost?.reset();
        },
    };
}
