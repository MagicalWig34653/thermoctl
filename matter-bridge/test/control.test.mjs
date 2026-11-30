import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { lstat, readFile, unlink, writeFile } from 'node:fs/promises';
import { createConnection } from 'node:net';
import { join } from 'node:path';
import { test } from 'node:test';
import { setTimeout as pause } from 'node:timers/promises';
import { serveControl } from '../control.mjs';
import { redactPairing } from '../log.mjs';
import { loopbackBroker, temp, until, zoneFixtures } from './fixtures.mjs';
import { config, createController, virtualHost } from './matter.mjs';

const { startBridge } = await import('../service.mjs');
const { PaseClient } = await import('@matter/protocol');
const { QrPairingCodeCodec, SecureChannelStatusCode } = await import('@matter/types');

async function request(dir, ...chunks) {
    const socket = createConnection(join(dir, 'control.sock'));
    socket.setTimeout(3500, () => socket.destroy(new Error('Keine Antwort vom Steuer-Socket')));
    let response = '';
    socket.setEncoding('utf8');
    socket.on('data', chunk => { response += chunk; });
    const closed = once(socket, 'close');
    await once(socket, 'connect');
    for (const chunk of chunks) {
        if (typeof chunk === 'function') await chunk(socket);
        else socket.write(chunk);
    }
    if (!chunks.length) socket.end();
    await closed;
    const lines = response.split('\n');
    assert.equal(lines.length, 2, 'genau eine JSON-Zeile erwartet');
    assert.equal(lines[1], '');
    return JSON.parse(lines[0]);
}

function statusWithoutCodes(status) {
    return { ...status, pairing: status.pairing === null ? null : Boolean(status.pairing) };
}

function commission(controller, status) {
    const [{ passcode, discriminator }] = QrPairingCodeCodec.decode(status.pairing.qrPairingCode);
    return controller.peers.commission({ passcode, discriminator, timeout: 8000 });
}

test('control.sock: Multi-Admin, Ablauf, Entfernen, Reset und Neustart auf gleichem Speicher', { timeout: 60_000 }, async t => {
    const dir = await temp(t);
    const broker = await loopbackBroker(t, []);
    await virtualHost();
    const first = await createController(t, await temp(t), 'control-first', 5541);
    const second = await createController(t, await temp(t), 'control-second', 5542);
    const third = await createController(t, await temp(t), 'control-third', 5543);
    const fourth = await createController(t, await temp(t), 'control-fourth', 5544);
    const logs = [];
    const issued = [];
    const options = {
        windowDurationMs: 2500,
        output: code => issued.push(code),
        warning: message => logs.push(message),
        info: message => logs.push(message),
    };
    const settings = config(dir, broker.url);
    let bridge = await startBridge(settings, options);
    t.after(() => bridge.close());
    await until(broker.connected, 'Bridge verbindet sich nicht');
    assert.equal((await lstat(join(dir, 'control.sock'))).mode & 0o777, 0o700);
    const ask = (...chunks) => request(dir, ...chunks);
    const initialWindow = { open: true, kind: 'initial', expiresAt: null };
    const closedWindow = { open: false, kind: null, expiresAt: null };
    const initial = await ask('sta', 'tus\n');
    assert.deepEqual(statusWithoutCodes(initial), {
        ok: true, version: 1, online: true, mqttConnected: true, port: 5540, zones: zoneFixtures,
        entities: zoneFixtures.map(({ id, name }) => ({ function: 'thermostat', zoneId: id, name })),
        commissioned: false, fabrics: [], window: initialWindow, pairing: true,
    });
    assert.match(initial.pairing.manualPairingCode, /^\d{11}$/);
    assert.match(initial.pairing.qrPairingCode, /^MT:/);
    assert.deepEqual(statusWithoutCodes(await ask('open-window\n')), statusWithoutCodes(initial));
    const unknown = { ok: false, error: 'unknown_command' };
    assert.deepEqual(await ask('unknown\n'), unknown);
    assert.deepEqual(await ask('ä'.repeat(32) + '\n'), unknown);
    assert.deepEqual(await ask('status'), unknown);
    assert.deepEqual(await ask('remove-fabric 200\n'), { ok: false, error: 'unknown_fabric' });

    const manifest = () => readFile(join(dir, 'instance.json'), 'utf8').then(JSON.parse);
    const endpoints = () => [...bridge.zones.values()].map(({ endpoint }) => endpoint.number);
    const before = await manifest();
    const numbers = endpoints();

    const firstPeer = await commission(first, initial);
    const paired = await ask('status\n');
    assert.equal(paired.commissioned, true);
    assert.equal(paired.pairing, null);
    assert.deepEqual(paired.window, closedWindow);
    assert.equal(paired.fabrics.length, 1);
    assert.deepEqual(Object.keys(paired.fabrics[0]).sort(), ['index', 'label', 'vendorId', 'vendorName']);
    const firstFabric = paired.fabrics[0];

    const opened = await ask('open-window\n');
    assert.equal(opened.window.open, true);
    assert.equal(opened.window.kind, 'additional');
    assert.ok(Date.parse(opened.window.expiresAt) > Date.now());
    assert.ok(opened.pairing.manualPairingCode !== initial.pairing.manualPairingCode);
    assert.ok((await ask('status\n')).pairing.qrPairingCode === opened.pairing.qrPairingCode);
    const closed = await ask('close-window\n');
    // Use the known IP so failed discovery cannot masquerade as a revoked PASE window.
    const address = { type: 'udp', ip: '10.10.10.11', port: 5540 };
    const candidate = await second.peers.forDescriptor({ addresses: [address], deviceIdentifier: 'closed-window' });
    const [{ passcode: revokedPasscode }] = QrPairingCodeCodec.decode(opened.pairing.qrPairingCode);
    // The controller wraps the status from the secure channel in a generic connection error.
    let paseStatus;
    const pair = PaseClient.prototype.pair;
    const attempt = t.mock.method(PaseClient.prototype, 'pair', async function (...args) {
        try {
            return await pair.apply(this, args);
        } catch (error) {
            paseStatus = error.protocolStatusCode;
            throw error;
        }
    });
    try {
        await assert.rejects(() => candidate.commission({
            passcode: revokedPasscode, timeout: 1500, continueCommissioningAfterPase: () => false,
        }));
        assert.equal(paseStatus, SecureChannelStatusCode.InvalidParam, 'Geschlossenes Fenster muss PASE abweisen');
    } finally {
        attempt.mock.restore();
    }
    assert.deepEqual(closed.window, closedWindow);
    assert.equal(closed.pairing, null);

    const expiring = await ask('open-window\n');
    assert.ok(expiring.pairing.manualPairingCode !== opened.pairing.manualPairingCode);
    const expired = await until(async () => {
        const current = await ask('status\n');
        return !current.window.open && current;
    }, 'Kopplungsfenster läuft nicht ab');
    assert.equal(expired.pairing, null);

    const additional = await ask('open-window\n');
    const secondPeer = await commission(second, additional);
    const two = await ask('status\n');
    assert.deepEqual(two.window, closedWindow);
    assert.equal(two.pairing, null);
    assert.equal(two.fabrics.length, 2);
    const readLabel = peer => peer.getStateOf('basicInformation', ['nodeLabel'], {
        includeKnownVersions: true, abort: AbortSignal.timeout(2500),
    });
    assert.equal((await readLabel(firstPeer)).nodeLabel, 'thermoctl');
    assert.equal((await readLabel(secondPeer)).nodeLabel, 'thermoctl');
    const removed = await ask(`remove-fabric ${firstFabric.index}\n`);
    await assert.rejects(() => readLabel(firstPeer), 'Entfernte Fabric darf nicht mehr lesen');
    assert.equal((await readLabel(secondPeer)).nodeLabel, 'thermoctl');
    assert.deepEqual(removed.fabrics, two.fabrics.filter(fabric => fabric.index !== firstFabric.index));

    const replacement = await ask('open-window\n');
    await commission(third, replacement);
    assert.equal((await ask('status\n')).fabrics.length, 2);
    const reset = await ask('reset-pairing\n');
    assert.equal(reset.ok, true);
    assert.equal(reset.online, true);
    assert.equal(reset.commissioned, false);
    assert.deepEqual(reset.fabrics, []);
    assert.deepEqual(reset.window, initialWindow);
    assert.ok(reset.pairing.manualPairingCode === initial.pairing.manualPairingCode);
    assert.ok(reset.pairing.qrPairingCode === initial.pairing.qrPairingCode);
    assert.deepEqual(endpoints(), numbers);
    assert.deepEqual(await manifest(), before);
    await commission(fourth, reset);
    const lastFabric = (await ask('status\n')).fabrics[0];
    const lastRemoved = await ask(`remove-fabric ${lastFabric.index}\n`);
    assert.equal(lastRemoved.commissioned, false);
    assert.deepEqual(lastRemoved.window, initialWindow);
    await bridge.close();
    bridge = await startBridge(settings, options);
    assert.deepEqual(endpoints(), numbers);
    assert.deepEqual(await manifest(), before);
    const restarted = await ask('status\n');
    assert.equal(restarted.commissioned, false);
    assert.ok(restarted.pairing.manualPairingCode === initial.pairing.manualPairingCode);
    assert.equal(issued.length, 1);
    for (const { pairing } of [initial, opened, expiring, additional, replacement]) {
        for (const code of Object.values(pairing)) assert.ok(logs.every(line => !line.includes(code)));
    }
});

function runMain(env, { virtual = false, passcode } = {}) {
    const forcePasscode = passcode === undefined ? '' : `
        const { PaseClient } = await import('@matter/protocol');
        PaseClient.generateRandomPasscode = () => ${passcode};`;
    const args = virtual
        ? ['--input-type=module', '-e',
            `await (await import('./test/matter.mjs')).virtualHost(); ${forcePasscode} await import('./main.mjs');`]
        : ['main.mjs'];
    const child = spawn(process.execPath, args, {
        cwd: new URL('../', import.meta.url),
        env: { PATH: process.env.PATH, ...env },
        stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', chunk => { stdout += chunk; });
    child.stderr.on('data', chunk => { stderr += chunk; });
    return {
        child,
        started: () => stderr.includes('Matter-Bridge gestartet'),
        result: once(child, 'close').then(([code]) => ({ code, stdout, stderr })),
    };
}

test('control.sock: ein angenommenes Kommando darf länger als zwei Sekunden dauern', async t => {
    const dir = await temp(t);
    const close = await serveControl(dir, async command => {
        await pause(2200);
        return { ok: true, command };
    }, assert.fail);
    t.after(close);
    assert.deepEqual(await request(dir, 'status\n'), { ok: true, command: 'status' });
});

test('control.sock: ignoriert Bytes hinter der ersten vollständigen Zeile', async t => {
    const dir = await temp(t);
    const { promise: entered, resolve: enter } = Promise.withResolvers();
    const dispatched = [];
    const close = await serveControl(dir, async command => {
        dispatched.push(command);
        if (dispatched.length === 2) enter();
        await pause(100);
        return { ok: true, command };
    }, assert.fail);
    t.after(close);
    const response = { ok: true, command: 'status' };
    assert.deepEqual(await request(dir, 'status\n' + 'x'.repeat(128)), response);
    assert.deepEqual(await request(dir, 'status\n', async socket => {
        await entered;
        socket.write('ignored\n');
    }), response);
    assert.deepEqual(dispatched, ['status', 'status']);
});

test('Logmaskierung: siebenstellige Passcodes und Kopplungscodes, lesbare Diagnosewerte', () => {
    const diagnosis = '2026-11-30T09:45:00.123Z Zone 65533 Port 5540 Matter.js 0.18.0 Ablauf 900000 ms';
    assert.equal(redactPairing(diagnosis), diagnosis);
    assert.equal(redactPairing('PIN=3472581 Code=3497-011-2332 QR=MT:Y.K9042'), 'PIN=*** Code=*** QR=***');
});

test('Codes des Zusatzfensters fehlen in stdout und in Matter.js-Debugausgaben', { timeout: 20_000 }, async t => {
    const storage = await temp(t);
    const broker = await loopbackBroker(t, []);
    await virtualHost();
    const controller = await createController(t, await temp(t), 'control-logs', 5541);
    const bridge = await startBridge(config(storage, broker.url));
    t.after(() => bridge.close());
    const initial = await request(storage, 'status\n');
    const [{ passcode: initialPasscode }] = QrPairingCodeCodec.decode(initial.pairing.qrPairingCode);
    await commission(controller, initial);
    await bridge.close();

    const shortPasscode = initialPasscode === 3472581 ? 3472582 : 3472581;
    const running = runMain({
        MATTER_BRIDGE_STORAGE_DIR: storage,
        MATTER_BRIDGE_ZONES: JSON.stringify(zoneFixtures),
        MATTER_BRIDGE_MQTT_URL: broker.url,
        MATTER_BRIDGE_LOG_LEVEL: 'debug',
    }, { virtual: true, passcode: shortPasscode });
    t.after(async () => {
        running.child.kill('SIGTERM');
        await running.result;
    });
    await until(running.started, 'Gekoppelte Bridge startet nicht');
    const opened = await request(storage, 'open-window\n');
    assert.equal(opened.window?.kind, 'additional');
    const { qrPairingCode, manualPairingCode } = opened.pairing;
    const [{ passcode }] = QrPairingCodeCodec.decode(qrPairingCode);
    assert.ok(passcode === shortPasscode, 'siebenstelliger Passcode erwartet');
    running.child.kill('SIGTERM');
    const { code, stdout, stderr } = await running.result;
    assert.equal(code, 0);
    assert.ok(stderr.includes('DeviceCommissioner'), 'Matter.js-Debugausgaben erwartet');
    for (const [stream, log] of [['stdout', stdout], ['stderr', stderr]]) {
        assert.ok(!log.includes(String(passcode)), `Passcode in ${stream}`);
        assert.ok(!log.includes(manualPairingCode), `Manueller Kopplungscode in ${stream}`);
        assert.ok(!log.includes('MT:'), `QR-Kopplungscode in ${stream}`);
    }
});

test('last-error.json: Konfigurations- und Startfehler werden privat gespeichert, erfolgreicher Start räumt auf', { timeout: 20_000 }, async t => {
    const dir = await temp(t);
    const storage = join(dir, 'bridge');
    const file = join(storage, 'last-error.json');
    const env = { MATTER_BRIDGE_STORAGE_DIR: storage, MATTER_BRIDGE_ZONES: JSON.stringify(zoneFixtures) };
    const invalid = await runMain({ ...env, MATTER_BRIDGE_MQTT_URL: 'mqtt://secret:12345678901@broker' }).result;
    assert.equal(invalid.code, 1);
    assert.equal(invalid.stdout, '');
    const { at, message } = JSON.parse(await readFile(file, 'utf8'));
    assert.equal(new Date(at).toISOString(), at);
    assert.match(message, /Konfiguration mqttUrl/);
    assert.doesNotMatch(message, /\d{8,}|MT:/);
    assert.equal((await lstat(file)).mode & 0o777, 0o600);

    const broker = await loopbackBroker(t, []);
    const validEnv = { ...env, MATTER_BRIDGE_MQTT_URL: broker.url, MATTER_BRIDGE_LOG_LEVEL: 'debug' };
    const valid = runMain(validEnv, { virtual: true });
    t.after(async () => {
        valid.child.kill('SIGTERM');
        await valid.result;
    });
    await until(valid.started, 'Bridge startet nach Konfigurationsfehler nicht');
    await assert.rejects(lstat(file), { code: 'ENOENT' });
    const running = await request(storage, 'status\n');
    assert.equal(running.online, true);
    valid.child.kill('SIGTERM');
    const result = await valid.result;
    assert.equal(result.code, 0);
    assert.equal(result.stdout.split('Matter-Kopplungscode: ').length - 1, 1);
    assert.doesNotMatch(result.stderr, /\d{8,}|MT:/);

    const socket = join(storage, 'control.sock');
    await writeFile(socket, 'Nutzerdaten', { flag: 'wx' });
    const blocked = await runMain(validEnv, { virtual: true }).result;
    assert.equal(blocked.code, 1);
    assert.equal(blocked.stdout, '');
    assert.equal(await readFile(socket, 'utf8'), 'Nutzerdaten');
    const startupError = JSON.parse(await readFile(file, 'utf8'));
    assert.match(startupError.message, /Steuer-Socket/);
    assert.doesNotMatch(startupError.message, /\d{8,}|MT:/);
    assert.equal((await lstat(file)).mode & 0o777, 0o600);
    await unlink(socket);

    const recovered = runMain(validEnv, { virtual: true });
    t.after(async () => {
        recovered.child.kill('SIGTERM');
        await recovered.result;
    });
    await until(recovered.started, 'Bridge startet nach Freigabe des Steuer-Sockets nicht');
    await assert.rejects(lstat(file), { code: 'ENOENT' });
    recovered.child.kill('SIGTERM');
    const after = await recovered.result;
    assert.equal(after.code, 0);
    assert.equal(after.stdout, '');
    for (const secret of Object.values(running.pairing)) {
        assert.ok([result.stderr, blocked.stderr, after.stderr].every(line => !line.includes(secret)));
    }
});
