// Records today's behaviour of the bridge as contract fixtures under contracts/matter (see contracts/README.md).
// UPDATE_CONTRACTS=1 writes them; otherwise any drift fails. All input data is synthetic.
// Matter runs on the virtual network only; MQTT runs against an in-process broker on 127.0.0.1.
import './no-udp.mjs';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import crypto from 'node:crypto';
import { once } from 'node:events';
import { mkdir, readdir, readFile, rm, stat, writeFile } from 'node:fs/promises';
import { syncBuiltinESMExports } from 'node:module';
import { createConnection, createServer } from 'node:net';
import { join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import { setTimeout as pause } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { Aedes } from 'aedes';
import { loopbackBroker, prefix, temp, until } from './fixtures.mjs';
import { config, createController, virtualHost } from './matter.mjs';
import { readConfig } from '../config.mjs';
import { serveControl } from '../control.mjs';
import { normalizeFunctions, parseFunctions, plantFunctions, zoneFunctions } from '../function-config.mjs';
import { serveHealth } from '../health.mjs';
import { createIdentity, versionNumber } from '../identity.mjs';
import { redactPairing } from '../log.mjs';
import { connectMqtt } from '../mqtt.mjs';
import { replaceJson } from '../storage-files.mjs';

const { Crypto, Environment } = await import('@matter/main');
const { DeviceCommissioner, FabricManager, FailsafeContext, SessionManager } = await import('@matter/protocol');
const { Thermostat } = await import('@matter/main/clusters/thermostat');
const { parseState, ZoneBackend } = await import('../bridge.mjs');
const { commissioningCommands } = await import('../commissioning.mjs');
const { startBridge } = await import('../service.mjs');
const { entityKey, openStorage, pairingFingerprint } = await import('../storage.mjs');

const update = process.env.UPDATE_CONTRACTS === '1';
const bridgeDir = fileURLToPath(new URL('..', import.meta.url));
const contracts = fileURLToPath(new URL('../../contracts/matter/', import.meta.url));
const syntheticKey = '0123456789abcdef'.repeat(4);
const syntheticPairing = { passcode: 12345679, discriminator: 1234 };

const sorted = value => Array.isArray(value) ? value.map(sorted)
    : value !== null && typeof value === 'object'
        ? Object.fromEntries(Object.keys(value).sort().filter(key => value[key] !== undefined)
            .map(key => [key, sorted(value[key])]))
        : value;

async function contract(t, stem, source, cases) {
    const text = JSON.stringify(sorted({
        contract: `matter/${stem}`, source: source.map(name => `matter-bridge/${name}`), cases,
    }), null, 2) + '\n';
    const path = join(contracts, `${stem}.json`);
    if (update) {
        await mkdir(contracts, { recursive: true });
        await writeFile(path, text);
        return;
    }
    const committed = await readFile(path, 'utf8').catch(() => assert.fail(`Missing contracts/matter/${stem}.json`));
    assert.deepEqual(JSON.parse(text), JSON.parse(committed), `contracts/matter/${stem}.json drifted`);
    assert.equal(text, committed, `contracts/matter/${stem}.json formatting drifted`);
}

const c = (name, input, expected) => ({ name, input, expected });
const attempt = run => {
    try {
        return { ok: run() };
    } catch (error) {
        return { error: error.message };
    }
};

// Makes the next generated instance key predictable. Only the 32 byte key of a new manifest is replaced.
async function withInstanceKey(key, run) {
    const original = crypto.randomBytes;
    let used = false;
    crypto.randomBytes = (size, ...rest) => {
        if (size !== 32 || used || rest.length) return original(size, ...rest);
        used = true;
        return Buffer.from(key, 'hex');
    };
    syncBuiltinESMExports();
    try {
        return await run();
    } finally {
        crypto.randomBytes = original;
        syncBuiltinESMExports();
    }
}

test('contract: configuration', async t => {
    const base = {
        MATTER_BRIDGE_MQTT_URL: 'mqtt://broker.example',
        MATTER_BRIDGE_STORAGE_DIR: '/data/matter',
        MATTER_BRIDGE_ZONES: '[{"id":1,"name":"Room A"}]',
    };
    const variants = {
        'defaults': {},
        'all fields': {
            MATTER_BRIDGE_MQTT_URL: 'mqtts://broker.example:8883', MATTER_BRIDGE_MQTT_USERNAME: 'example-user',
            MATTER_BRIDGE_MQTT_PASSWORD: 'example-password', MATTER_BRIDGE_TOPIC_PREFIX: '/home/heating/',
            MATTER_BRIDGE_MATTER_PORT: '5599', MATTER_BRIDGE_MIN_SETPOINT: '5.2', MATTER_BRIDGE_MAX_SETPOINT: '30.1',
            MATTER_BRIDGE_MAX_AGE_SECONDS: '60', MATTER_BRIDGE_LOG_LEVEL: 'debug', MATTER_BRIDGE_RUNTIME: 'addon',
        },
    };
    const invalid = {
        MQTT_URL: ['', 'http://broker.example', 'mqtt://user@broker.example', 'mqtt://broker.example/path',
            'mqtt://broker.example:0', 'mqtt://broker.example?x=1'],
        TOPIC_PREFIX: ['', '/', 'a//b', '$SYS', 'a/+', 'a/#', 'a b'],
        STORAGE_DIR: [' '],
        ZONES: ['not json', '[]', '{}', '[{"id":0,"name":"A"}]', '[{"id":1.5,"name":"A"}]',
            '[{"id":1,"name":" "}]', '[{"id":1,"name":"A"},{"id":1,"name":"B"}]', '[{"id":1,"name":"A","x":1}]',
            JSON.stringify([{ id: 1, name: 'Ä'.repeat(17) }])],
        MIN_SETPOINT: ['-20.1', '5.25', 'x'],
        MAX_SETPOINT: ['35.1', '-20.0'],
        MATTER_PORT: ['0', '65536', '1.5'],
        MAX_AGE_SECONDS: ['0', '86401'],
        LOG_LEVEL: ['trace'],
    };
    for (const [field, values] of Object.entries(invalid)) {
        for (const value of values) variants[`${field} = ${JSON.stringify(value)}`] = { [`MATTER_BRIDGE_${field}`]: value };
    }
    variants['password without username'] = { MATTER_BRIDGE_MQTT_PASSWORD: 'example-password' };
    const cases = Object.entries(variants).map(([name, extra]) => {
        const env = { ...base, ...extra };
        return c(name, { env }, attempt(() => readConfig(env)));
    });

    const dir = await temp(t);
    const file = join(dir, 'config.json');
    const files = {
        'config file': [{ mqttUrl: 'mqtt://file.example', zones: [{ id: 2, name: 'Room B' }], matterPort: 5550,
            storageDir: '/data/matter' }, {}],
        'environment overrides file': [{ mqttUrl: 'mqtt://file.example', zones: [{ id: 2, name: 'Room B' }],
            storageDir: '/data/matter' }, { MATTER_BRIDGE_MQTT_URL: 'mqtt://env.example' }],
        'unknown field in file': [{ unknown: true }, {}],
        'file is not an object': [[], {}],
    };
    for (const [name, [content, env]] of Object.entries(files)) {
        await writeFile(file, JSON.stringify(content));
        cases.push(c(name, { file: content, env }, attempt(() => readConfig({ ...env, MATTER_BRIDGE_CONFIG: file }))));
    }
    cases.push(c('config file missing', { env: { MATTER_BRIDGE_CONFIG: '<missing>' } },
        attempt(() => readConfig({ MATTER_BRIDGE_CONFIG: join(dir, 'missing') }))));
    await contract(t, 'config', ['config.mjs'], cases);
});

test('contract: MQTT state parsing', async t => {
    const limits = { minSetpoint: 520, maxSetpoint: 3010 };
    const payloads = {
        operating_mode: ['off', 'manual', 'auto', 'heat', 'OFF', ''],
        would_heat: ['true', 'false', 'True', '1'],
        override_active: ['true', 'false', 'on'],
        current_temperature: ['21', '21.3', '21.35', '-5.05', '-273.15', '-273.16', '327.67', '327.68', '21.355',
            '1e1', ' 21', '21,5', 'nan', '1'.repeat(25)],
        outdoor_temperature: ['8', '8.4', '-5.235', '-5.225', '8.405', '-273.150', '-273.151', '327.670', '327.671', '8.4000'],
        setpoint: ['5.2', '5.1', '21', '21.0', '30.1', '30.2', '21.25', '100', 'off'],
    };
    const cases = Object.entries(payloads).flatMap(([key, values]) => values.map(payload =>
        c(`${key} ${JSON.stringify(payload)}`, { key, payload, ...limits },
            parseState(key, Buffer.from(payload), limits) ?? null)));

    const backend = new ZoneBackend(1, { ...limits, maxAgeMs: 300_000 }, () => {}, { warning() {}, info() {} });
    for (const [ageMs, label] of [[1000, 'fresh'], [299_000, 'just below max age'], [301_000, 'expired']]) {
        backend.receive('setpoint', Buffer.from('21.0'));
        backend.receive('operating_mode', Buffer.from('auto'));
        const now = performance.now() + ageMs;
        cases.push(c(`zone state ${label}`, { ageMs, maxAgeMs: 300_000, setpoint: '21.0', operating_mode: 'auto' },
            { setpoint: backend.value('setpoint', now), reachable: backend.reachableAt(now) }));
    }
    await contract(t, 'mqtt-state-parsing', ['bridge.mjs'], cases);
});

test('contract: function configuration', async t => {
    const texts = {
        'full': '{"version":1,"zones":{"1":["boost","thermostat","window_alarm","sensor_fault","temperature","window_contact"]},"plant":["armed","outdoor_temperature"]}',
        'empty': '{"version":1,"zones":{},"plant":[]}',
        'unknown codes are dropped': '{"version":1,"zones":{"1":["future","thermostat","armed"]},"plant":["boost","x"]}',
        'wrong version': '{"version":2,"zones":{},"plant":[]}',
        'extra key': '{"version":1,"zones":{},"plant":[],"x":1}',
        'missing plant': '{"version":1,"zones":{}}',
        'zone id zero': '{"version":1,"zones":{"0":[]},"plant":[]}',
        'zone id leading zero': '{"version":1,"zones":{"01":[]},"plant":[]}',
        'zone id unsafe': '{"version":1,"zones":{"9007199254740993":[]},"plant":[]}',
        'duplicate code': '{"version":1,"zones":{"1":["boost","boost"]},"plant":[]}',
        'duplicate escaped key': '{"version":1,"zones":{"11":[],"\\u0031\\u0031":[]},"plant":[]}',
        'non string code': '{"version":1,"zones":{},"plant":[false]}',
        'empty code': '{"version":1,"zones":{},"plant":[""]}',
        'not json': 'synthetic text',
        'empty payload': '',
    };
    const cases = Object.entries(texts).map(([name, payload]) =>
        c(name, { payload }, parseFunctions(Buffer.from(payload))));
    cases.push(c('invalid UTF-8', { payloadHex: 'fffe' }, parseFunctions(Buffer.from('fffe', 'hex'))));
    const head = '{"version":1,"zones":{},"plant":[]}';
    for (const bytes of [1024 * 1024, 1024 * 1024 + 1]) {
        cases.push(c(`payload of ${bytes} bytes`, { payload: head, paddedWithSpacesToBytes: bytes },
            parseFunctions(Buffer.from(head.padEnd(bytes)))));
    }
    cases.push(c('known codes', null, { zoneFunctions, plantFunctions, normalizeNull: normalizeFunctions(null) }));
    await contract(t, 'function-config', ['function-config.mjs'], cases);
});

test('contract: identity', async t => {
    const cases = ['0.0.0', '1.2.3', '4294.967.295', '4294.967.296', '1.1000.0', '1.0.1000', '1.2', '1.2.3rc1']
        .map(version => c(`version ${version}`, { version }, attempt(() => versionNumber(version))));
    const storage = { serialNumber: input => `serial(${input})`, uniqueId: () => 'unique()' };
    for (const runtime of ['docker', 'addon', 'other', null]) {
        cases.push(c(`root identity, runtime ${runtime}`, { version: '1.2.3', runtime },
            createIdentity(storage, '1.2.3', runtime ?? undefined).root));
    }
    const { bridged } = createIdentity(storage, '1.2.3', 'docker');
    for (const code of [...zoneFunctions, ...plantFunctions]) {
        const zoneId = plantFunctions.includes(code) ? null : 7;
        cases.push(c(`bridged identity ${code}`, { code, zoneId, version: '1.2.3' }, bridged(code, zoneId)));
    }
    await contract(t, 'identity', ['identity.mjs'], cases);
});

test('contract: storage layout', async t => {
    const root = await temp(t);
    const dir = join(root, 'storage');
    const nodeDir = join(dir, 'thermoctl-bridge');
    const open = zones => openStorage({ storageDir: dir, zones: zones.map(id => ({ id, name: `Room ${id}` })) });
    const manifest = async () => JSON.parse(await readFile(join(dir, 'instance.json'), 'utf8'));
    const commissioned = { state: { commissioning: syntheticPairing }, lifecycle: { isCommissioned: false } };
    const cases = [
        c('entity keys', [['thermostat', 1], ['armed', null]], [entityKey('thermostat', 1), entityKey('armed', null)]),
        c('pairing fingerprint (SHA-256 of passcode:discriminator)', syntheticPairing, pairingFingerprint(syntheticPairing)),
    ];
    const view = async (storage, zones) => ({
        manifest: await manifest().catch(() => null),
        thermostats: Object.fromEntries(storage.entries),
        entities: Object.fromEntries([...zones.flatMap(id => zoneFunctions.slice(1).map(code => [code, id])),
            ...plantFunctions.map(code => [code, null])]
            .map(([code, id]) => [entityKey(code, id), storage.entity(code, id)])),
        serials: Object.fromEntries(['bridge', 'thermostat:11', 'armed:plant'].map(key => [key, storage.serialNumber(key)])),
        uniqueId: storage.uniqueId(),
        functions: storage.functions,
    });
    async function step(name, input, storage, zones) {
        cases.push(c(name, input, await view(storage, zones)));
    }

    let storage = await withInstanceKey(syntheticKey, () => open([11, 22]));
    await step('new storage, zones 11 and 22', { instanceKey: syntheticKey, zones: [11, 22] }, storage, [11, 22]);
    await storage.save(commissioned);
    await step('save pairing identity', syntheticPairing, storage, [11, 22]);
    const requested = [['thermostat', 11], ['boost', 11], ['temperature', 22], ['armed', null]]
        .map(([code, zoneId]) => ({ function: code, zoneId }));
    await storage.reserveEntities(requested);
    await step('reserve entities', requested, storage, [11, 22]);
    await storage.reserveEntities(requested);
    await step('reserving again changes nothing', requested, storage, [11, 22]);
    const functions = { version: 1, zones: { 11: ['thermostat', 'boost'], 22: ['temperature'] }, plant: ['armed'] };
    await storage.saveFunctions(functions);
    await step('save function configuration', functions, storage, [11, 22]);
    const live = { 22: ['temperature'] };
    await storage.retireMissingZones(live);
    await step('retire zone 11', live, storage, [11, 22]);
    await storage.release();

    // Minimal Matter.js database: exactly what the bridge checks before it reopens a storage.
    await mkdir(nodeDir, { recursive: true });
    await writeFile(join(nodeDir, 'driver.json'), '{"kind":"sqlite","type":"kv"}');
    const db = new DatabaseSync(join(nodeDir, 'storage.db'));
    db.exec('CREATE TABLE kvstore (context TEXT, key TEXT, value_type TEXT, value_json TEXT)');
    const insert = db.prepare("INSERT INTO kvstore VALUES ('root.commissioning', ?, 'json', ?)");
    for (const [key, value] of Object.entries(syntheticPairing)) insert.run(key, JSON.stringify(value));
    db.close();

    storage = await open([11, 22, 33]);
    await step('reopen with new zone 33, retired zone 11 stays retired', { zones: [11, 22, 33] }, storage, [22, 33]);
    await storage.reserveEntities([{ function: 'boost', zoneId: 33 }]);
    await step('new entity never reuses a retired number', [{ function: 'boost', zoneId: 33 }], storage, [22, 33]);
    const printed = [];
    await storage.issueCode({ ...commissioned, state: { commissioning: { pairingCodes: { manualPairingCode: '<code>' } } } },
        code => printed.push(code));
    await storage.issueCode(commissioned, code => printed.push(code));
    cases.push(c('pairing code is issued once', { calls: 2 }, { printed, codeIssued: (await manifest()).codeIssued }));
    const other = attempt(() => null);
    try {
        await storage.save({ state: { commissioning: { passcode: 1, discriminator: 2 } } });
    } catch (error) {
        other.error = error.message;
    }
    cases.push(c('different pairing identity is refused', { passcode: 1, discriminator: 2 }, { error: other.error }));
    await storage.release();

    const file = await readFile(join(dir, 'instance.json'), 'utf8');
    cases.push(c('manifest file format', null, {
        mode: ((await stat(join(dir, 'instance.json'))).mode & 0o777).toString(8),
        compactJsonWithNewline: file === `${JSON.stringify(JSON.parse(file))}\n`,
        keyOrder: Object.keys(JSON.parse(file)),
    }));

    const good = await manifest();
    async function refusal(name, input, damage) {
        await writeFile(join(dir, 'instance.json'), JSON.stringify(good));
        await damage();
        const error = await open([22]).then(async opened => {
            await opened.release();
            return null;
        }, failure => failure.message.replaceAll(dir, '<storage>'));
        cases.push(c(name, input, { error }));
    }
    const damaged = {
        'wrong version': { version: 2 },
        'short key': { key: 'ab' },
        'allocation zero': { allocations: [0] },
        'duplicate allocation': { allocations: [11, -11] },
        'thermostat among entities': { entityAllocations: [['thermostat', 22]] },
        'entity of retired zone': { entityAllocations: [['boost', 11]] },
        'invalid function configuration': { functionConfig: {} },
        'pairing fingerprint mismatch': { pairingFingerprint: '0'.repeat(64) },
    };
    for (const [name, patch] of Object.entries(damaged)) {
        await refusal(name, { manifestPatch: patch },
            () => writeFile(join(dir, 'instance.json'), JSON.stringify({ ...good, ...patch })));
    }
    await refusal('manifest missing in non-empty directory', { delete: 'instance.json' },
        () => rm(join(dir, 'instance.json')));
    await refusal('database missing', { delete: 'thermoctl-bridge/storage.db' }, () => rm(join(nodeDir, 'storage.db')));
    await contract(t, 'storage-layout', ['storage.mjs', 'storage-files.mjs'], cases);
});

const socketExchange = (path, chunks, end) => new Promise((done, fail) => {
    const socket = createConnection(path);
    let response = '';
    socket.setEncoding('utf8').on('data', chunk => { response += chunk; });
    socket.on('error', fail);
    socket.on('close', () => done(response));
    socket.on('connect', () => {
        for (const chunk of chunks) socket.write(chunk);
        if (end) socket.end();
    });
});

function run(script, env) {
    const child = spawn(process.execPath, [join(bridgeDir, script)], { env: { PATH: process.env.PATH, ...env } });
    let stderr = '';
    let stdout = '';
    child.stderr.on('data', chunk => { stderr += chunk; });
    child.stdout.on('data', chunk => { stdout += chunk; });
    return once(child, 'close').then(([exitCode]) => ({ exitCode, stderr, stdout }));
}

test('contract: health, control socket, startup error and log redaction', async t => {
    const dir = await temp(t);
    const env = {
        MATTER_BRIDGE_STORAGE_DIR: dir, MATTER_BRIDGE_MQTT_URL: 'mqtt://127.0.0.1:1',
        MATTER_BRIDGE_ZONES: '[{"id":1,"name":"Room A"}]',
    };
    const health = [];
    for (const healthy of [true, false]) {
        const close = await serveHealth(dir, () => healthy, () => {});
        const response = await socketExchange(join(dir, 'health.sock'), [], false);
        const { exitCode } = await run('healthcheck.mjs', env);
        await close();
        health.push(c(healthy ? 'healthy' : 'unhealthy', { socket: 'health.sock', healthy }, { response, exitCode }));
    }
    health.push(c('no socket', { socket: null }, { exitCode: (await run('healthcheck.mjs', env)).exitCode }));
    await writeFile(join(dir, 'health.sock'), '');
    health.push(c('regular file at socket path', { socket: 'regular file' },
        { error: await serveHealth(dir, () => true, () => {}).then(() => null, error => error.message) }));
    health.push(c('socket path too long', { pathBytesAbove: 100 },
        { error: await serveHealth(join(dir, 'x'.repeat(100)), () => true, () => {}).then(() => null, error => error.message) }));
    await rm(join(dir, 'health.sock'));

    const handled = [];
    const close = await serveControl(dir, async command => {
        handled.push(command);
        if (command === 'fail') throw new Error('synthetic');
        return { ok: true, command };
    }, () => {});
    const requests = {
        'line is passed to the handler': [['status\n'], false],
        'split line': [['sta', 'tus\n'], false],
        'only the first line counts': [['status\nreset-pairing\n'], false],
        'end without newline': [['status'], true],
        'line of 64 bytes': [[`${'a'.repeat(63)}\n`], false],
        'line of 65 bytes': [[`${'a'.repeat(64)}\n`], false],
        'no newline, timeout after 2 s': [['status'], false],
        'handler throws': [['fail\n'], false],
    };
    const control = [];
    for (const [name, [chunks, end]] of Object.entries(requests)) {
        handled.length = 0;
        const response = await socketExchange(join(dir, 'control.sock'), chunks, end);
        control.push(c(name, { chunks, clientEnds: end }, { handled: [...handled], response }));
    }
    control.push(c('socket permissions', null, { mode: ((await stat(join(dir, 'control.sock'))).mode & 0o777).toString(8) }));
    await close();
    await contract(t, 'control-socket', ['control.mjs'], control);
    await contract(t, 'health', ['health.mjs', 'healthcheck.mjs'], health);

    const failed = join(dir, 'failed');
    const result = await run('main.mjs', { MATTER_BRIDGE_STORAGE_DIR: failed, MATTER_BRIDGE_MQTT_URL: 'http://broker.example' });
    const { at, message } = JSON.parse(await readFile(join(failed, 'last-error.json'), 'utf8'));
    const startup = [c('invalid configuration', { env: { MATTER_BRIDGE_MQTT_URL: 'http://broker.example' } }, {
        exitCode: result.exitCode, stdout: result.stdout, message,
        stderrContainsMessage: result.stderr.includes(`${message}\n`),
        atIsIsoUtc: new Date(at).toISOString() === at,
    })];
    await replaceJson(failed, 'sample.json', { a: 1 });
    startup.push(c('atomic JSON write', { a: 1 }, {
        content: await readFile(join(failed, 'sample.json'), 'utf8'),
        files: (await readdir(failed)).sort(),
    }));
    for (const input of ['code MT:Y.K9042C00KA0648G00 end', 'manual 1234-567-8901', 'digits 1234567', 'short 123456', 'port 5540']) {
        startup.push(c(`redact ${input.split(' ')[0]} ${input.length}`, input, redactPairing(input)));
    }
    await contract(t, 'startup-and-logs', ['main.mjs', 'storage-files.mjs', 'log.mjs'], startup);
});

test('contract: commissioning commands', { timeout: 30_000 }, async t => {
    t.mock.timers.enable({ apis: ['Date'], now: Date.parse('2030-01-01T00:00:00.000Z') });
    const realCrypto = Environment.default.get(Crypto);
    let fabrics = [];
    const calls = [];
    const withLeave = fabric => ({ ...fabric, async leave() {
        calls.push(`leave ${fabric.fabricIndex}`);
        fabrics = fabrics.filter(other => other.fabricIndex !== fabric.fabricIndex);
    } });
    const manager = {
        get length() { return fabrics.length; },
        get fabrics() { return fabrics.map(withLeave); },
        map: callback => fabrics.map(callback),
        maybeFor: index => fabrics.filter(fabric => fabric.fabricIndex === index).map(withLeave)[0],
    };
    const commissioner = {
        windowStatus: 0,
        isFailsafeArmed: false,
        async endCommissioning() { calls.push('endCommissioning'); this.windowStatus = 0; },
        async allowEnhancedCommissioning(discriminator, server, options) {
            calls.push(`allowEnhancedCommissioning ${discriminator} timeoutMs ${Number(options.timeout)}`);
            this.windowStatus = 1;
        },
    };
    const fakeCrypto = {
        randomUint32: 23456789, randomUint16: 2345, randomBytes: size => new Uint8Array(size),
    };
    const services = new Map([
        [FabricManager, manager], [DeviceCommissioner, commissioner], [Crypto, fakeCrypto],
        [SessionManager, { crypto: realCrypto, getPaseSession: () => undefined }],
    ]);
    const node = {
        env: { get: key => services.get(key), maybeGet: key => key === FailsafeContext ? undefined : services.get(key) },
        lifecycle: { isOnline: true },
        state: {
            commissioning: { ...syntheticPairing, pairingCodes: { qrPairingCode: '<initial qr>', manualPairingCode: '<initial manual>' } },
            basicInformation: { vendorId: 0xfff1, productId: 0x8000 },
            network: { discoveryCapabilities: { onIpNetwork: true } },
        },
        async act() { calls.push('enterCommissionableMode'); commissioner.windowStatus = 2; },
    };
    const zones = [{ id: 1, name: 'Room A' }];
    const handle = commissioningCommands(node, { matterPort: 5540, zones }, () => true, 900_000,
        () => [{ function: 'thermostat', zoneId: 1, name: 'Room A' }]);
    const cases = [];
    async function step(name, command, before = {}) {
        if (before.fabrics) fabrics = before.fabrics;
        if ('windowStatus' in before) commissioner.windowStatus = before.windowStatus;
        if ('failsafeArmed' in before) commissioner.isFailsafeArmed = before.failsafeArmed;
        calls.length = 0;
        const response = await handle(command);
        cases.push(c(name, { command, ...before }, { response, calls: [...calls] }));
    }
    const fabric = (fabricIndex, rootVendorId) => ({ fabricIndex, label: `Home ${fabricIndex}`, rootVendorId });
    await step('status, window closed, unpaired', 'status');
    await step('open window while unpaired', 'open-window');
    await step('close window while unpaired is a no-op', 'close-window');
    await step('status with known and unknown vendors', 'status', {
        fabrics: [fabric(1, 0x1349), fabric(2, 0x1384), fabric(3, 0x6006), fabric(4, 0x134b), fabric(5, 0x9999)], windowStatus: 0,
    });
    await step('open additional window', 'open-window', { fabrics: [fabric(1, 0x1349)] });
    await step('open again keeps the window', 'open-window');
    await step('close additional window', 'close-window');
    await step('open while failsafe is armed', 'open-window', { failsafeArmed: true });
    await step('open while a foreign window is open', 'open-window', { failsafeArmed: false, windowStatus: 2 });
    await step('remove unknown fabric', 'remove-fabric 9', { windowStatus: 0, fabrics: [fabric(1, 0x1349), fabric(2, 0x6006)] });
    await step('remove one of two fabrics', 'remove-fabric 2');
    await step('remove last fabric revokes the window first', 'remove-fabric 1');
    await step('reset pairing', 'reset-pairing', { fabrics: [fabric(1, 0x1349), fabric(2, 0x6006)], windowStatus: 0 });
    for (const command of ['remove-fabric', 'remove-fabric -1', 'STATUS', '']) {
        await step(`unknown command ${JSON.stringify(command)}`, command);
    }
    commissioner.endCommissioning = async () => { throw new Error('synthetic'); };
    await step('close fails', 'close-window', { fabrics: [fabric(1, 0x1349)], windowStatus: 1 });
    await step('reset fails', 'reset-pairing');
    await step('remove fails', 'remove-fabric 1');
    await contract(t, 'commissioning', ['commissioning.mjs'], cases);
});

test('contract: MQTT connection', { timeout: 30_000 }, async t => {
    const broker = await Aedes.createBroker();
    const server = createServer(broker.handle);
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    const wire = [];
    let current;
    broker.preConnect = (client, packet, done) => {
        wire.push({ connect: { clean: packet.clean, username: packet.username ?? null,
            password: packet.password?.toString() ?? null, will: packet.will ?? null } });
        done(null, true);
    };
    broker.on('clientReady', client => { current = client; });
    broker.on('subscribe', list => wire.push({ subscribe: list.map(({ topic, qos }) => ({ topic, qos })) }));
    broker.authorizePublish = (client, packet, done) => {
        if (client) wire.push({ publish: { topic: packet.topic, payload: packet.payload.toString(), qos: packet.qos, retain: packet.retain } });
        done(null);
    };
    const inject = (topic, payload, retain) => new Promise(done =>
        broker.publish({ cmd: 'publish', topic, payload: Buffer.from(payload), qos: 1, retain }, done));
    await inject('t/plain', 'stored plain', true);
    await inject('t/retained', 'stored retained', true);
    const received = [];
    const events = [];
    const route = topic => [topic, payload => received.push({ topic, payload: payload.toString() })];
    const client = connectMqtt({
        mqttUrl: `mqtt://127.0.0.1:${server.address().port}`, mqttUsername: 'example-user', mqttPassword: 'example-password',
    }, new Map([route('t/plain'), route('t/retained')]), () => events.push('reset'),
    { info: message => events.push(message), warning: message => events.push(message) }, new Set(['t/retained']));
    t.after(async () => {
        await client.close();
        await new Promise(done => broker.close(done));
        await new Promise(done => server.close(done));
    });
    const cases = [];
    const take = () => ({ wire: wire.splice(0), delivered: received.splice(0), events: events.splice(0) });
    const settle = async () => {
        await pause(300);
        return take();
    };
    await until(() => client.connected, 'MQTT connect missing');
    cases.push(c('connect: only allowlisted retained topics are delivered', {
        brokerRetained: { 't/plain': 'stored plain', 't/retained': 'stored retained' }, acceptRetained: ['t/retained'],
    }, await settle()));
    await inject('t/plain', 'live', false);
    cases.push(c('live message', { topic: 't/plain', payload: 'live' }, await settle()));
    const accepted = client.publish('t/command', '21.5');
    cases.push(c('publish', { topic: 't/command', payload: '21.5' }, { accepted, ...await settle() }));
    current.conn.destroy();
    await until(() => !client.connected, 'MQTT disconnect missing');
    const offline = client.publish('t/command', 'lost');
    await until(() => client.connected, 'MQTT reconnect missing', 8000);
    cases.push(c('connection loss: nothing is queued, reconnect resubscribes', { publishWhileDisconnected: 'lost' },
        { accepted: offline, ...await settle() }));
    await contract(t, 'mqtt-connection', ['mqtt.mjs'], cases);
});

const zoneList = [{ id: 11, name: 'Room A' }, { id: 22, name: 'Synthetic room with long ÄÖÜ' }];
const stateValues = {
    current_temperature: '19.50', setpoint: '21.0', operating_mode: 'auto', would_heat: 'true', override_active: 'false',
    window_open_by_temperature: 'true', sensor_fault: 'ON', window_alarm: 'ON',
};
const zoneTopic = (id, key) => `${prefix}/zones/${id}/state/${key}`;

function snapshot(bridge) {
    const endpoints = [...bridge.aggregator.parts].sort((a, b) => a.number - b.number);
    return Object.fromEntries(endpoints.map(endpoint => {
        const { bridgedDeviceBasicInformation: info, descriptor, thermostat, onOff, booleanState, temperatureMeasurement } =
            endpoint.state;
        return [endpoint.number, {
            deviceTypes: descriptor.deviceTypeList.map(entry => Number(entry.deviceType)).sort((a, b) => a - b),
            clusters: descriptor.serverList.map(Number).sort((a, b) => a - b),
            nodeLabel: info.nodeLabel, uniqueId: info.uniqueId, serialNumber: info.serialNumber,
            productName: info.productName, vendorName: info.vendorName, reachable: info.reachable,
            ...(thermostat ? { thermostat: {
                localTemperature: thermostat.localTemperature, occupiedHeatingSetpoint: thermostat.occupiedHeatingSetpoint,
                systemMode: thermostat.systemMode, heating: thermostat.thermostatRunningState.heat,
                minHeatSetpointLimit: thermostat.minHeatSetpointLimit, maxHeatSetpointLimit: thermostat.maxHeatSetpointLimit,
                controlSequenceOfOperation: thermostat.controlSequenceOfOperation,
            } } : {}),
            ...(onOff ? { onOff: onOff.onOff } : {}),
            ...(booleanState ? { stateValue: booleanState.stateValue } : {}),
            ...(temperatureMeasurement ? { measuredValue: temperatureMeasurement.measuredValue } : {}),
        }];
    }));
}

// Endpoints that differ from the previous snapshot; null marks a removed endpoint.
function changes(before, after) {
    return Object.fromEntries([...new Set([...Object.keys(before), ...Object.keys(after)])]
        .filter(number => JSON.stringify(before[number]) !== JSON.stringify(after[number]))
        .map(number => [number, after[number] ?? null]));
}

test('contract: endpoints and MQTT wire behaviour of the running bridge', { timeout: 120_000 }, async t => {
    const dir = join(await temp(t), 'bridge');
    const broker = await loopbackBroker(t, []);
    await virtualHost(11);
    const controller = await createController(t, await temp(t), 'contracts', 5541);
    const retained = { [`${prefix}/state/outdoor_temperature`]: '8.400', [`${prefix}/state/armed`]: 'false' };
    for (const [key, value] of Object.entries(stateValues)) retained[zoneTopic(11, key)] = value;
    const functions = { version: 1, zones: { 11: zoneFunctions, 22: ['thermostat'] }, plant: plantFunctions };
    for (const [topic, payload] of Object.entries(retained)) await broker.publish(topic, payload);
    retained[`${prefix}/matter/config`] = JSON.stringify(functions);
    await broker.publish(`${prefix}/matter/config`, retained[`${prefix}/matter/config`]);

    const warnings = [];
    const settings = config(dir, broker.url, zoneList, { MATTER_BRIDGE_RUNTIME: 'docker' });
    const bridge = await withInstanceKey(syntheticKey, () =>
        startBridge(settings, { version: '1.2.3', warning: message => warnings.push(message) }));
    t.after(() => bridge.close());
    await until(() => [...bridge.aggregator.parts].length === 9, 'Configured endpoints missing', 8000);
    await pause(900);

    const cases = [];
    let previous = snapshot(bridge);
    cases.push(c('subscriptions', { topicPrefix: prefix, zones: [11, 22] }, { topics: broker.subscribed().sort() }));
    cases.push(c('start with retained messages: only configuration and alarm topics apply',
        { instanceKey: syntheticKey, zones: zoneList, minSetpoint: '5.2', maxSetpoint: '30.1', retained },
        { endpoints: previous, publishes: broker.publishes.splice(0) }));
    const root = bridge.node.state.basicInformation;
    cases.push(c('bridge node basic information', { version: '1.2.3', runtime: 'docker' }, Object.fromEntries(
        ['nodeLabel', 'vendorName', 'vendorId', 'productName', 'productLabel', 'productId', 'productUrl', 'serialNumber',
            'uniqueId', 'hardwareVersion', 'hardwareVersionString', 'softwareVersion', 'softwareVersionString']
            .map(key => [key, root[key]]))));

    async function step(name, input, action, wait = 900) {
        warnings.length = 0;
        const error = await action().then(() => null, failure => ({ matterStatus: failure.code ?? failure.message }));
        await pause(wait);
        const next = snapshot(bridge);
        cases.push(c(name, input, {
            publishes: broker.publishes.splice(0), changedEndpoints: changes(previous, next),
            warnings: [...warnings], ...(error ?? {}),
        }));
        previous = next;
    }
    const send = messages => async () => {
        for (const [topic, payload] of messages) await broker.publish(topic, payload, false);
    };
    const states = (name, messages, wait) => step(name, { mqtt: messages.map(([topic, payload]) => ({ topic, payload })) },
        send(messages), wait);
    const zoneStates = (id, values) => Object.entries(values).map(([key, value]) => [zoneTopic(id, key), value]);

    await states('fresh states for zone 11 and plant', [...zoneStates(11, stateValues),
        [`${prefix}/state/outdoor_temperature`, '-5.235'], [`${prefix}/state/armed`, 'true']]);
    await states('fresh states for zone 22', zoneStates(22, {
        current_temperature: '17.25', setpoint: '18.3', operating_mode: 'off', would_heat: 'false', override_active: 'false',
    }));
    await states('alarms clear and window closes', zoneStates(11, {
        sensor_fault: 'OFF', window_alarm: 'OFF', window_open_by_temperature: 'false',
    }));
    await states('invalid values', [...zoneStates(11, {
        current_temperature: '', sensor_fault: 'maybe', window_open_by_temperature: 'maybe',
    }), [`${prefix}/state/outdoor_temperature`, 'x']]);
    await states('valid values again', zoneStates(11, { current_temperature: '20.00', window_open_by_temperature: 'false' }));

    const { passcode, discriminator } = bridge.node.state.commissioning;
    const peer = await controller.peers.commission({ passcode, discriminator, timeout: 8000 });
    const remoteParts = () => [...peer.parts].flatMap(endpoint => [...endpoint.parts]);
    await until(() => remoteParts().length === 9, 'Controller misses endpoints', 8000);
    const remoteByLabel = label => {
        const [number] = Object.entries(previous).find(([, endpoint]) => endpoint.nodeLabel === label);
        return remoteParts().find(endpoint => endpoint.number === Number(number));
    };
    const a = remoteByLabel('Room A');
    const boost = remoteByLabel('Room A Boost');
    const { Off, Heat, Cool } = Thermostat.SystemMode;
    const write = (name, patch, wait) => step(name, { matterWrite: { endpoint: a.number, thermostat: patch } },
        () => a.setStateOf('thermostat', patch), wait);

    await write('write setpoint 22.3', { occupiedHeatingSetpoint: 2230 });
    await step('rapid setpoint writes publish the last value only',
        { matterWrite: { endpoint: a.number, occupiedHeatingSetpoints: [2240, 2250, 2260] } }, async () => {
            for (const occupiedHeatingSetpoint of [2240, 2250, 2260]) {
                await a.setStateOf('thermostat', { occupiedHeatingSetpoint });
            }
        });
    await step('SetpointRaiseLower +0.5', { matterCommand: { endpoint: a.number, setpointRaiseLower: { mode: 0, amount: 5 } } },
        () => a.commandsOf('thermostat').setpointRaiseLower({ mode: Thermostat.SetpointRaiseLowerMode.Heat, amount: 5 }));
    await write('write Heat while already heating', { systemMode: Heat });
    await write('write Off', { systemMode: Off });
    await states('thermoctl confirms off', zoneStates(11, { operating_mode: 'off', setpoint: '16.0' }));
    await write('setpoint while off is rejected', { occupiedHeatingSetpoint: 2200 });
    await step('switch on and echo the old setpoint', { matterWrite: { endpoint: a.number, sequence: [
        { systemMode: Heat }, { occupiedHeatingSetpoint: 1600 }] } }, async () => {
        await a.setStateOf('thermostat', { systemMode: Heat });
        await a.setStateOf('thermostat', { occupiedHeatingSetpoint: 1600 });
    });
    await states('thermoctl confirms auto', zoneStates(11, { operating_mode: 'auto', setpoint: '21.0' }), 1500);
    await write('cooling mode is rejected', { systemMode: Cool });
    await write('setpoint below the limit is rejected', { occupiedHeatingSetpoint: 510 });
    await write('setpoint off the tenth grid is rejected', { occupiedHeatingSetpoint: 2231 });
    await write('limit write is rejected', { minHeatSetpointLimit: 700 });

    const press = (name, command, wait) => step(name, { matterCommand: { endpoint: boost.number, onOff: command } },
        () => boost.commandsOf('onOff')[command](), wait);
    await press('boost on', 'on');
    await states('thermoctl reports the override', zoneStates(11, { override_active: 'true' }));
    await press('boost on while already on', 'on');
    await press('boost off', 'off');
    await states('thermoctl reports the override ended', zoneStates(11, { override_active: 'false' }));
    await press('boost toggle', 'toggle');

    await step('connection loss and reconnect', { brokerDropsConnection: true }, async () => {
        const before = broker.connects.length;
        broker.dropConnection();
        await until(() => broker.connects.length > before && broker.subscribed().length > 0, 'Reconnect missing', 8000);
    });
    await write('write without fresh state is rejected', { occupiedHeatingSetpoint: 2200 });

    const configure = (name, payload) => states(name, [[`${prefix}/matter/config`, payload]], 1500);
    await configure('configuration disables everything except zone 22 thermostat',
        JSON.stringify({ version: 1, zones: { 11: [], 22: ['thermostat'] }, plant: [] }));
    await configure('configuration enables everything again with the same numbers', JSON.stringify(functions));
    await configure('invalid configuration is ignored', '{"version":2}');
    await configure('zone 11 deleted in thermoctl', JSON.stringify({ version: 1, zones: { 22: ['thermostat'] }, plant: [] }));
    await configure('deleted zone 11 does not come back', JSON.stringify(functions));
    await contract(t, 'endpoints-and-wire', ['service.mjs', 'entities.mjs', 'bridge.mjs', 'storage.mjs', 'mqtt.mjs'], cases);

    const db = new DatabaseSync(join(dir, 'thermoctl-bridge', 'storage.db'), { readOnly: true });
    const schema = db.prepare("SELECT sql FROM sqlite_master WHERE name = 'kvstore'").get().sql;
    const parts = db.prepare("SELECT DISTINCT context, key FROM kvstore WHERE context = 'root.commissioning' AND key IN ('passcode', 'discriminator') ORDER BY key").all();
    db.close();
    const manifest = JSON.parse(await readFile(join(dir, 'instance.json'), 'utf8'));
    await contract(t, 'storage-directory', ['service.mjs', 'storage.mjs'], [c('running bridge', null, {
        files: (await readdir(dir)).sort(),
        nodeFiles: (await readdir(join(dir, 'thermoctl-bridge'))).filter(name => !/-(wal|shm|journal)$/.test(name)).sort(),
        driver: JSON.parse(await readFile(join(dir, 'thermoctl-bridge', 'driver.json'), 'utf8')),
        kvstoreSchema: schema,
        pairingIdentityRows: parts,
        manifest: { ...manifest, pairingFingerprint: '<random per installation>' },
    })]);
});

test('contract directory holds no stale files', async () => {
    const expected = ['commissioning', 'config', 'control-socket', 'endpoints-and-wire', 'function-config', 'health',
        'identity', 'mqtt-connection', 'mqtt-state-parsing', 'startup-and-logs', 'storage-directory', 'storage-layout'];
    assert.deepEqual((await readdir(resolve(contracts))).sort(), expected.map(name => `${name}.json`));
});
