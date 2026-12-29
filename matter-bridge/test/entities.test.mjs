import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { createConnection } from 'node:net';
import { join } from 'node:path';
import { test } from 'node:test';
import { setTimeout as pause } from 'node:timers/promises';
import { command, loopbackBroker, prefix, temp, until } from './fixtures.mjs';
import { config, createController, virtualHost } from './matter.mjs';

const { startBridge } = await import('../service.mjs');
const { Status } = await import('@matter/types');

const longName = 'Ä'.repeat(16);
const zones = [{ id: 11, name: longName }, { id: 22, name: 'Bad' }];
const basic = 'bridgedDeviceBasicInformation';
const identity = ep => ep.getStateOf(basic, ['uniqueId', 'nodeLabel']);
async function identify(endpoints) {
    return Promise.all(endpoints.toSorted((a, b) => a.number - b.number).map(async ep => {
        const { uniqueId, nodeLabel } = await identity(ep);
        assert.match(uniqueId, /^[a-f0-9]{32}$/);
        return [ep.number, uniqueId, nodeLabel];
    }));
}
const configTopic = `${prefix}/matter/config`;
const manifestName = 'instance.json';

async function status(dir) {
    const socket = createConnection(join(dir, 'control.sock'));
    socket.setTimeout(2000, () => socket.destroy(new Error('Status fehlt')));
    socket.write('status\n');
    let response = '';
    for await (const chunk of socket.setEncoding('utf8')) response += chunk;
    return JSON.parse(response);
}

async function setup(t, maxAge = '3') {
    const dir = await temp(t);
    const broker = await loopbackBroker(t, zones.map(({ id }) => ({
        id, setpoint: '21.0', operating_mode: 'auto', current_temperature: '21.35', override_active: 'false',
    })));
    await virtualHost();
    const controller = await createController(t, await temp(t), 'functions', 5541);
    const settings = config(dir, broker.url, zones, { MATTER_BRIDGE_MAX_AGE_SECONDS: maxAge });
    const warnings = [];
    let bridge = await startBridge(settings, { warning: m => warnings.push(m) });
    t.after(() => bridge.close());
    await until(broker.connected, 'MQTT-Abonnement fehlt');
    const { passcode, discriminator } = bridge.node.state.commissioning;
    const peer = await controller.peers.commission({ passcode, discriminator, timeout: 8000 });
    const aggregator = [...peer.parts][0];
    async function parts(size, excluded) {
        await until(async () => {
            const { partsList } = await aggregator.getStateOf('descriptor');
            return partsList.length === size && !partsList.includes(excluded);
        },
            `Controller erwartet ${size} Endpunkte`);
        const numbers = (await aggregator.getStateOf('descriptor')).partsList;
        await until(() => numbers.every(number => [...aggregator.parts].some(
            ep => ep.number === number && ep.behaviors.has(basic),
        )), 'Controller hat neue Endpunkte nicht eingelesen');
        return [...aggregator.parts].filter(ep => numbers.includes(ep.number));
    }
    async function enable(zoneFunctions, plant = []) {
        await broker.publish(configTopic, JSON.stringify({ version: 1, zones: zoneFunctions, plant }));
    }
    return {
        dir, broker, settings, warnings, parts, enable, status: () => status(dir),
        async restart(restartedSettings = settings) {
            await bridge.close();
            bridge = await startBridge(restartedSettings, { warning: m => warnings.push(m) });
            assert.equal(bridge.node.lifecycle.isCommissioned, true);
        },
        get bridge() { return bridge; },
    };
}

test('Matter-Konfiguration schaltet Endpunkte ohne neue Fabric und mit Identität aus 0.28.0 um', async t => {
    const fixture = await setup(t);
    const { dir, broker, enable, parts, warnings } = fixture;
    const original = (await parts(2)).find(ep => ep.number === 2);
    const before = await identity(original);
    assert.match(before.uniqueId, /^[a-f0-9]{32}$/);
    const path = join(dir, manifestName);
    const { version, key, allocations, codeIssued, pairingFingerprint } = JSON.parse(await readFile(path, 'utf8'));
    await fixture.bridge.close();
    await writeFile(path, JSON.stringify({ version, key, allocations, codeIssued, pairingFingerprint }));
    await fixture.restart();
    await until(broker.connected, 'MQTT nach Upgrade fehlt');
    assert.equal((await identity(original)).uniqueId, before.uniqueId);

    await enable({ 11: ['window_contact', 'future_code'], 22: ['thermostat'], 999: ['temperature'] }, ['outdoor_temperature']);
    await until(async () => (await fixture.status()).entities?.length === 3,
        'Steuer-Socket muss die tatsächlich angebotenen Endpunkte melden');
    assert.deepEqual((await fixture.status()).entities, [
        { function: 'window_contact', zoneId: 11, name: `${'Ä'.repeat(12)} Fenster` },
        { function: 'thermostat', zoneId: 22, name: 'Bad' },
        { function: 'outdoor_temperature', zoneId: null, name: 'Außentemperatur' },
    ]);
    const enabled = await parts(3);
    assert.ok(!enabled.some(ep => ep.number === 2));
    assert.equal((await fixture.status()).fabrics.length, 1);
    const identities = await identify(enabled);

    await enable({ 11: ['thermostat'], 22: ['thermostat'] });
    const restored = (await parts(2)).find(ep => ep.number === original.number);
    assert.equal((await identity(restored)).uniqueId, before.uniqueId);
    await enable({ 11: ['window_contact'], 22: ['thermostat'] }, ['outdoor_temperature']);
    assert.deepEqual(await identify(await parts(3)), identities);

    // Ungültige retained Nachricht bleibt absichtlich beim Broker liegen.
    for (const invalid of [
        '{"version":2,"zones":{},"plant":[]}',
        '{"version":1,"zones":{"0":[]},"plant":[]}',
        '{"version":1,"zones":{"11":[],"\\u0031\\u0031":[]},"plant":[]}',
        '{"version":1,"zones":{"11":["boost","boost"]},"plant":[]}',
        '{"version":1,"zones":{},"plant":[false]}',
        'x'.repeat(1024 * 1024 + 1),
        'privater MQTT-Inhalt',
    ]) {
        const count = warnings.length;
        await broker.publish(configTopic, invalid);
        await until(() => warnings.length > count, 'Ungültige Konfiguration wurde nicht protokolliert');
        assert.equal(warnings.at(-1).includes(invalid), false);
        assert.deepEqual(await identify(await parts(3)), identities);
    }
    await fixture.restart();
    assert.deepEqual(await identify(await parts(3)), identities);
    assert.equal((await fixture.status()).fabrics.length, 1);
    await enable({ 11: [], 22: [] });
    await parts(0);
    // Raum 22 ist bereits abgeschaltet und fehlt nun nach seiner Löschung in thermoctl.
    await enable({ 11: [] });
    await until(async () => {
        const manifest = JSON.parse(await readFile(path, 'utf8'));
        return !Object.hasOwn(manifest.functionConfig.zones, '22');
    }, 'Konfiguration nach der Raumlöschung wurde nicht übernommen');
    await parts(0);
    assert.deepEqual((await fixture.status()).entities, []);
    await fixture.restart();
    await parts(0);
    assert.deepEqual((await fixture.status()).entities, []);
    await enable({ 11: ['window_contact'], 22: ['thermostat'] }, ['outdoor_temperature']);
    assert.deepEqual(await identify(await parts(2)), identities.filter(([number]) => number !== 3));
    broker.assertWireDiscipline();
});

test('Raumlöschung entfernt Thermostat und Boost dauerhaft aus dem Identitätsregister', async t => {
    const fixture = await setup(t);
    const path = join(fixture.dir, manifestName);
    await fixture.enable({ 11: ['thermostat', 'boost'], 22: ['thermostat'] });
    const old = (await fixture.parts(3)).filter(ep => ep.number !== 3);
    const oldIdentities = await identify(old);
    await fixture.enable({ 22: ['thermostat'] });
    await fixture.parts(1);
    const manifest = JSON.parse(await readFile(path, 'utf8'));
    assert.ok(!manifest.allocations.includes(11));
    assert.ok(!manifest.entityAllocations.some(entry => entry?.[1] === 11));

    await fixture.restart();
    await fixture.parts(1);
    const replacement = { id: 33, name: 'Ersatzraum' };
    await fixture.restart({ ...fixture.settings, zones: [zones[1], replacement] });
    await until(fixture.broker.connected, 'MQTT nach Neustart fehlt');
    await fixture.parts(1);
    await fixture.enable({ 22: ['thermostat'], 33: ['thermostat', 'boost'] });
    const remaining = await fixture.parts(3);
    for (const [number, id] of await identify(remaining)) {
        assert.ok(oldIdentities.every(([oldNumber, oldId]) => oldNumber !== number && oldId !== id));
    }
});

test('retained Konfiguration und Alarmzustände werden beim ersten Start übernommen', async t => {
    // Konfiguration der Test-Bridge vor dem ersten Verbindungsaufbau veröffentlichen.
    const dir = await temp(t);
    const broker = await loopbackBroker(t, [{ id: 11 }], { zoneCount: 1 });
    await broker.publish(configTopic, '{"version":1,"zones":{"11":["sensor_fault"]},"plant":[]}');
    await broker.publish(`${prefix}/zones/11/state/sensor_fault`, 'ON');
    await broker.publish(`${prefix}/zones/11/state/setpoint`, '21.0');
    await broker.publish(`${prefix}/zones/11/state/operating_mode`, 'auto');
    await virtualHost();
    const controller = await createController(t, await temp(t), 'retained', 5541);
    const bridge = await startBridge(config(dir, broker.url, [zones[0]]));
    t.after(() => bridge.close());
    await until(async () => (await status(dir)).entities?.[0]?.function === 'sensor_fault',
        'Retained Konfiguration wurde beim Start nicht angewendet');
    const { passcode, discriminator } = bridge.node.state.commissioning;
    const peer = await controller.peers.commission({ passcode, discriminator, timeout: 8000 });
    const endpoint = [...[...peer.parts][0].parts][0];
    assert.equal((await endpoint.getStateOf(basic)).reachable, false);
    assert.equal((await endpoint.getStateOf('booleanState')).stateValue, false);
    await broker.simulator.set(11, 'setpoint', '21.0');
    await broker.simulator.set(11, 'operating_mode', 'auto');
    await until(async () => (await endpoint.getStateOf(basic)).reachable, 'Frischer Zonenzustand fehlt');
});

test('Matter-Controller liest Kontakte und Temperaturen mit korrekter Polarität und Ablaufzeit', async t => {
    const { broker, enable, parts } = await setup(t, '2');
    await enable({ 11: ['window_contact', 'temperature', 'sensor_fault', 'window_alarm'], 22: ['thermostat'] },
        ['outdoor_temperature', 'armed']);
    const endpoints = new Map();
    for (const ep of await parts(7)) endpoints.set((await identity(ep)).nodeLabel, ep);
    const identities = await identify([...endpoints.values()]);
    await enable({ 11: [], 22: ['thermostat'] });
    assert.deepEqual((await parts(1)).map(ep => ep.number), [3]);
    await enable({ 11: ['window_contact', 'temperature', 'sensor_fault', 'window_alarm'], 22: ['thermostat'] },
        ['outdoor_temperature', 'armed']);
    assert.deepEqual(await identify(await parts(7)), identities);
    for (const ep of await parts(7)) endpoints.set((await identity(ep)).nodeLabel, ep);
    for (const [name, ep] of endpoints) {
        if (name !== 'Bad') assert.equal((await ep.getStateOf(basic, ['reachable'])).reachable, false);
    }

    const entries = [
        ['Fenster', 'window_open_by_temperature', 'true', 'false', 'booleanState', 'stateValue', false, true],
        ['Temperatur', 'current_temperature', '20.42', '21.35', 'temperatureMeasurement', 'measuredValue', 2042, 2135],
        ['Störung', 'sensor_fault', 'ON', 'OFF', 'booleanState', 'stateValue', false, true],
        ['Fensteralarm', 'window_alarm', 'ON', 'OFF', 'booleanState', 'stateValue', false, true],
        ['Außentemperatur', 'outdoor_temperature', '-5.23', '8.40', 'temperatureMeasurement', 'measuredValue', -523, 840, true],
        ['Regelung nur zur Probe', 'armed', 'false', 'true', 'booleanState', 'stateValue', false, true, true],
    ];
    const reachable = ep => ep.getStateOf(basic).then(state => state.reachable);
    await broker.simulator.refresh();
    for (const [label, key, first, second, cluster, attribute, value, next, plant] of entries) {
        await t.test(label, async () => {
            const pair = [...endpoints].find(([name]) => plant ? name === label : name.endsWith(` ${label}`));
            assert.ok(pair, `Matter-Endpunkt ${label} fehlt`);
            const [name, ep] = pair;
            assert.ok(Buffer.byteLength(name) <= 32);
            if (['sensor_fault', 'window_alarm'].includes(key)) {
                assert.equal((await ep.getStateOf(cluster))[attribute], true, 'Ein nie empfangener Alarm gilt als geschlossen');
            }
            const topic = plant ? `${prefix}/state/${key}` : `${prefix}/zones/11/state/${key}`;
            await broker.publish(topic, first);
            await until(async () => (await ep.getStateOf(cluster))[attribute] === value && await reachable(ep),
                `Erster Zustand für ${label} fehlt`);
            await assert.rejects(ep.setStateOf(cluster, { [attribute]: next }), { code: Status.UnsupportedWrite });
            await broker.publish(topic, second);
            await until(async () => (await ep.getStateOf(cluster))[attribute] === next, `Zustandswechsel für ${label} fehlt`);
        });
    }

    // Alarme bleiben auch bei erhöhtem Alter gültig, solange nur der Zonenstatus weiterläuft.
    for (let i = 0; i < 5; i++) {
        await broker.simulator.set(11, 'setpoint', '21.0');
        await broker.simulator.set(11, 'operating_mode', 'auto');
        await pause(500);
    }
    for (const [name, ep] of endpoints) {
        if (name === 'Bad') continue;
        const alarm = / (Störung|Fensteralarm)$/.test(name);
        assert.equal(await reachable(ep), alarm, name);
        if (name.endsWith('temperatur') || name.endsWith(' Temperatur')) {
            assert.equal((await ep.getStateOf('temperatureMeasurement')).measuredValue, null);
        }
    }
    await until(async () => !(await reachable([...endpoints].find(([name]) => name.endsWith(' Störung'))[1])),
        'Störung muss bei veralteter Zone unerreichbar werden');
    assert.deepEqual(broker.commands, []);
});

test('Boost-Befehle werden entdoppelt und mit MQTT abgeglichen', async t => {
    const { broker, enable, parts, restart, status } = await setup(t);
    await enable({ 11: ['boost'], 22: ['thermostat'] });
    await until(async () => (await status()).entities?.some(entry => entry.function === 'boost'), 'Boost-Endpunkt fehlt');
    let boost = (await parts(2, 2)).find(ep => ep.number !== 3);
    let controls = boost.commandsOf('onOff');
    const read = () => boost.getStateOf('onOff').then(state => state.onOff);
    const reachable = () => boost.getStateOf(basic).then(state => state.reachable);
    await assert.rejects(controls.on(), { code: Status.InvalidInState });
    await broker.simulator.refresh();
    await until(reachable, 'Boost nicht erreichbar');
    await controls.off();
    assert.equal(broker.commands.length, 0);
    // Simulator lehnt den Befehl ab. Ein, Toggle und OnWithTimedOff sind derselbe Wunsch.
    await controls.on();
    await controls.on();
    await controls.toggle();
    await controls.onWithTimedOff({ onOffControl: { acceptOnlyWhenOn: false }, onTime: 1, offWaitTime: 0 });
    await until(() => broker.commands.length > 0, 'Boost fehlt auf MQTT');
    const before = await identity(boost);
    await enable({ 11: [], 22: ['thermostat'] });
    await parts(1);
    await enable({ 11: ['boost'], 22: ['thermostat'] });
    boost = (await parts(2, 2)).find(ep => ep.number !== 3);
    controls = boost.commandsOf('onOff');
    assert.deepEqual(await identity(boost), before);
    await pause(650);
    assert.equal(await read(), false);
    await controls.on();
    assert.deepEqual(broker.commands, [command(11, 'boost', 'boost')]);
    await broker.simulator.set(11, 'override_active', 'true');
    await until(read, 'Extern gesetzte Übersteuerung fehlt');
    await controls.on();
    await controls.off();
    await controls.off();
    await until(() => broker.commands.length >= 2, 'Abbruch fehlt auf MQTT');
    await broker.simulator.set(11, 'override_active', 'false');
    await until(async () => !(await read()), 'Bestätigter Abbruch fehlt');
    assert.deepEqual(broker.commands, [command(11, 'boost', 'boost'), command(11, 'cancel_override', 'cancel_override')]);
    broker.dropConnection();
    await until(async () => !(await reachable()), 'Boost bleibt ohne MQTT erreichbar');
    await assert.rejects(controls.on(), { code: Status.InvalidInState });
    await until(broker.connected, 'MQTT-Reconnect fehlt');
    await restart();
    await until(broker.connected, 'MQTT nach Neustart fehlt');
    await pause(550);
    assert.equal(broker.commands.length, 2, 'Reconnect und Neustart dürfen keine Befehle senden');
    broker.assertWireDiscipline();
});
