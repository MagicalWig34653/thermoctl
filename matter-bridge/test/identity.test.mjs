import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { test } from 'node:test';
import { loopbackBroker, temp, until } from './fixtures.mjs';
import { config, createController, virtualHost } from './matter.mjs';
import { createIdentity, versionNumber } from '../identity.mjs';

const { startBridge } = await import('../service.mjs');

const information = 'bridgedDeviceBasicInformation';
const pyproject = await readFile(new URL('../../pyproject.toml', import.meta.url), 'utf8');
const version = pyproject.match(/^version = "(\d+\.\d+\.\d+)"$/m)[1];
const numberOf = text => text.split('.').reduce((sum, part) => sum * 1000 + Number(part), 0);
const url = 'https://github.com/MagicalWig34653/thermoctl';

// Basisangaben vor BE34F167: Root wie in 0.28.0, Endpunkte aus dem zusammengefuehrten Stand.
const legacy = () => ({
    root: {
        nodeLabel: 'thermoctl', vendorName: 'thermoctl', productName: 'Matter Bridge', vendorId: 0xfff1,
        productId: 0x8000, hardwareVersion: 1, hardwareVersionString: 'container', softwareVersion: 1,
        softwareVersionString: '0.1.0',
    },
    bridged: () => ({}),
});

const products = {
    'thermostat:1': 'Heizzone',
    'window_contact:1': 'Fensterkontakt',
    'temperature:1': 'Temperatursensor',
    'boost:1': 'Boost-Schalter',
    'sensor_fault:1': 'Störungsmelder',
    'window_alarm:1': 'Fensteralarm',
    'thermostat:2': 'Heizzone',
    'outdoor_temperature:plant': 'Außentemperatursensor',
    'armed:plant': 'Regelungsstatus',
};
const functions = {
    version: 1,
    zones: {
        1: ['thermostat', 'window_contact', 'temperature', 'boost', 'sensor_fault', 'window_alarm'],
        2: ['thermostat'],
    },
    plant: ['outdoor_temperature', 'armed'],
};

test('unbekannte Betriebsmarkierungen bleiben bei Node.js', () => {
    const storage = { serialNumber: () => 'serial', uniqueId: () => 'id' };
    for (const runtime of [undefined, 'sonstige', 'constructor', '__proto__', 'toString']) {
        assert.equal(createIdentity(storage, version, runtime).root.hardwareVersionString, 'Node.js');
    }
});

test('die Versionszahl akzeptiert nur X.Y.Z im Uint32-Bereich', () => {
    assert.equal(versionNumber('1.2.3'), 1_002_003);
    assert.equal(versionNumber('4294.967.295'), 0xffff_ffff);
    for (const invalid of ['0.28.1abc', '0.28.1rc1', '0.28.1.post1', '1.1000.0', '4294.967.296']) {
        assert.throws(() => versionNumber(invalid), /X\.Y\.Z/);
    }
});

test('Hersteller, Modell, Seriennummer und Version kommen beim Controller an', { timeout: 120_000 }, async t => {
    const storage = join(await temp(t), 'bridge');
    const broker = await loopbackBroker(t, [{ id: 1 }, { id: 2 }]);
    await virtualHost(21);
    const controller = await createController(t, await temp(t), 'identity', 5561);
    const initial = config(storage, broker.url, [{ id: 1, name: 'Bad' }, { id: 2, name: 'Flur' }]);
    const codes = [];
    let bridge;
    t.after(() => bridge?.close());
    const start = async (options = {}, settings = initial) => {
        await bridge?.close();
        bridge = await startBridge(settings, { output: code => codes.push(code), ...options });
    };
    await start({ identity: legacy });
    await broker.publish(`${initial.topicPrefix}/matter/config`, JSON.stringify(functions));
    await until(() => bridge.aggregator.parts.size === 9, 'Neun Endpunkte fehlen');
    const { passcode, discriminator } = bridge.node.state.commissioning;
    const peer = await controller.peers.commission({ passcode, discriminator, timeout: 8000 });
    const endpoints = () => [...peer.parts].flatMap(part => [...part.parts]);
    await until(() => endpoints().length === 9, 'Controller sieht die neun Endpunkte nicht');
    const root = () => peer.stateOf('basicInformation');
    // Zuordnung ueber die Endpunktnummer; die Namen stammen aus dem Funktionsschluessel der Bridge.
    const keys = new Map();
    const manifest = JSON.parse(await readFile(join(storage, 'instance.json'), 'utf8'));
    manifest.allocations.forEach((id, index) => keys.set(index + 2, `thermostat:${id}`));
    manifest.entityAllocations.forEach(([code, id], index) => keys.set(65534 - index, `${code}:${id ?? 'plant'}`));
    const devices = async () => Object.fromEntries(await Promise.all(endpoints().map(async endpoint =>
        [keys.get(endpoint.number), { number: endpoint.number, ...await endpoint.getStateOf(information) }])));

    await until(() => root()?.hardwareVersionString === 'container', 'Ausgangswerte fehlen');
    const oldRoot = { ...root() };
    const oldDevices = await devices();
    assert.equal(oldDevices['thermostat:1'].serialNumber, undefined);

    await start({}, { ...initial, runtime: 'addon' });
    await until(() => root().softwareVersionString === version, 'Neue Version kommt ohne neues Koppeln nicht an', 20_000);
    await until(async () => Object.values(await devices()).every(device => device.softwareVersionString === version),
        'Neue Geraeteangaben kommen nicht an', 20_000);
    assert.equal(bridge.node.lifecycle.isCommissioned, true);
    assert.equal(codes.length, 1);
    const newRoot = { ...root() };
    const expected = {
        vendorName: 'thermoctl', vendorId: 0xfff1, productId: 0x8000, productName: 'Matter Bridge',
        productLabel: 'Matter Bridge', productUrl: url, hardwareVersion: 1,
        hardwareVersionString: 'Home-Assistant-Add-on', softwareVersion: numberOf(version),
        softwareVersionString: version, nodeLabel: 'thermoctl',
    };
    assert.deepEqual(Object.fromEntries(Object.keys(expected).map(key => [key, newRoot[key]])), expected);
    assert.match(newRoot.serialNumber, /^[A-F0-9]{32}$/);
    assert.equal(newRoot.uniqueId, oldRoot.uniqueId, 'uniqueId einer bestehenden Installation bleibt');
    assert.notEqual(newRoot.serialNumber, newRoot.uniqueId);

    const newDevices = await devices();
    assert.deepEqual(Object.keys(newDevices).sort(), Object.keys(products).sort());
    for (const [key, device] of Object.entries(newDevices)) {
        assert.deepEqual([device.vendorName, device.productName, device.softwareVersion, device.softwareVersionString],
            ['thermoctl', products[key], numberOf(version), version], key);
        assert.match(device.serialNumber, /^[A-F0-9]{32}$/);
        assert.equal(device.uniqueId, oldDevices[key].uniqueId, `uniqueId ${key}`);
        assert.equal(device.number, oldDevices[key].number, `Nummer ${key}`);
    }
    const serials = [newRoot, ...Object.values(newDevices)].map(device => device.serialNumber);
    assert.equal(new Set(serials).size, 10, 'Seriennummern sind eindeutig');
    const published = JSON.stringify([newRoot, newDevices]).toLowerCase();
    assert.equal(published.includes(manifest.key.slice(0, 16)), false, 'Der Instanzschluessel wird nie preisgegeben');

    // Neustart ohne Aenderung und danach mit hoeherer Version.
    await start({ version: '99.1.2' }, { ...initial, runtime: 'docker' });
    await until(() => root().softwareVersionString === '99.1.2', 'Versionssteigerung kommt nicht an', 20_000);
    await until(async () => Object.values(await devices()).every(device => device.softwareVersionString === '99.1.2'),
        'Geraeteversion steigt nicht', 20_000);
    assert.ok(root().softwareVersion > newRoot.softwareVersion);
    assert.equal(root().softwareVersion, 99_001_002);
    assert.equal(root().hardwareVersionString, 'Docker');
    assert.equal(root().serialNumber, newRoot.serialNumber);
    assert.equal(root().uniqueId, oldRoot.uniqueId);
    for (const [key, device] of Object.entries(await devices())) {
        assert.equal(device.serialNumber, newDevices[key].serialNumber, `Seriennummer ${key}`);
        assert.equal(device.softwareVersion, 99_001_002);
    }
});

test('neue Installation: Kennungen je Installation verschieden, Betriebsart ohne Abbild neutral', { timeout: 60_000 }, async t => {
    const broker = await loopbackBroker(t, [{ id: 1 }]);
    await virtualHost(22);
    const seen = [];
    for (let index = 0; index < 2; index++) {
        const settings = config(join(await temp(t), 'bridge'), broker.url, [{ id: 1, name: 'Bad' }]);
        let bridge = await startBridge(settings);
        t.after(() => bridge.close());
        const first = { ...bridge.node.state.basicInformation };
        assert.equal(first.hardwareVersionString, 'Node.js');
        assert.match(first.uniqueId, /^[a-f0-9]{32}$/);
        const { key } = JSON.parse(await readFile(join(settings.storageDir, 'instance.json'), 'utf8'));
        assert.notEqual(first.uniqueId, key.slice(0, 32));
        assert.notEqual(first.serialNumber.toLowerCase(), key.slice(0, 32));
        await bridge.close();
        bridge = await startBridge(settings);
        assert.equal(bridge.node.state.basicInformation.uniqueId, first.uniqueId);
        assert.equal(bridge.node.state.basicInformation.serialNumber, first.serialNumber);
        seen.push(first);
        await bridge.close();
    }
    assert.notEqual(seen[0].uniqueId, seen[1].uniqueId);
    assert.notEqual(seen[0].serialNumber, seen[1].serialNumber);
});
