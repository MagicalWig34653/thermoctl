import { constants } from 'node:fs';
import { access, lstat, mkdir, readdir, readFile } from 'node:fs/promises';
import { createHash, createHmac, randomBytes } from 'node:crypto';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fromJson } from '@matter/main';
import { NodeJsFilesystem } from '@matter/nodejs';
import { normalizeFunctions, plantFunctions, zoneFunctions } from './function-config.mjs';
import { replaceJson, startupErrorName } from './storage-files.mjs';

export const nodeId = 'thermoctl-bridge';
export class StorageError extends Error {}

const manifestName = 'instance.json';
const firstAdditionalEndpoint = 65534;
const lowestAdditionalEndpoint = 32768;
export const entityKey = (code, zoneId) => `${code}:${zoneId ?? 'plant'}`;

function derive(instanceKey, input) {
    return createHmac('sha256', instanceKey).update(input).digest('hex').slice(0, 32);
}

export function pairingFingerprint({ passcode, discriminator }) {
    return createHash('sha256').update(`${passcode}:${discriminator}`).digest('hex');
}

function validateManifest(value) {
    if (!value || value.version !== 1 || typeof value.key !== 'string' || !/^[a-f0-9]{64}$/.test(value.key)
        || typeof value.pairingFingerprint !== 'string' || !/^[a-f0-9]{64}$/.test(value.pairingFingerprint)
        || typeof value.codeIssued !== 'boolean' || !Array.isArray(value.allocations)) {
        throw new Error('Ungültiges Identitätsregister');
    }
    const ids = new Set();
    for (const [index, id] of value.allocations.entries()) {
        if (!Number.isSafeInteger(id) || id === 0 || ids.has(Math.abs(id)) || index + 2 > 65534) {
            throw new Error('Ungültige Endpoint-Zuordnung');
        }
        ids.add(Math.abs(id));
    }
    if ('functionConfig' in value && !normalizeFunctions(value.functionConfig)) {
        throw new Error('Ungültige gespeicherte Funktionskonfiguration');
    }
    if (!('entityAllocations' in value)) return;

    if (!Array.isArray(value.entityAllocations)) throw new Error('Ungültiges Funktionsregister');
    const liveIds = new Set(value.allocations.filter(id => id > 0));
    const keys = new Set();
    for (const [index, entry] of value.entityAllocations.entries()) {
        const number = firstAdditionalEndpoint - index;
        if (number <= value.allocations.length + 1 || number < lowestAdditionalEndpoint) {
            throw new Error('Ungültige Funktionszuordnung');
        }
        if (entry === null) continue;
        if (!Array.isArray(entry) || entry.length !== 2) throw new Error('Ungültige Funktionszuordnung');
        const [code, id] = entry;
        const key = entityKey(code, id);
        const valid = id === null ? plantFunctions.includes(code)
            : liveIds.has(id) && code !== 'thermostat' && zoneFunctions.includes(code);
        if (!valid || keys.has(key)) {
            throw new Error('Ungültige Funktionszuordnung');
        }
        keys.add(key);
    }
}

async function inspectDatabase(dir, manifest) {
    const path = join(dir, 'storage.db');
    if (!(await lstat(path)).isFile()) throw new Error('Matter-Datenbank fehlt');
    await access(dir, constants.W_OK);
    await access(path, constants.W_OK);
    const descriptor = JSON.parse(await readFile(join(dir, 'driver.json'), 'utf8'));
    if (descriptor.kind !== 'sqlite' || descriptor.type !== 'kv') throw new Error('Falscher Matter-Speichertreiber');

    const db = new DatabaseSync(path, { readOnly: true });
    try {
        if (db.prepare('PRAGMA quick_check').get().quick_check !== 'ok') throw new Error('SQLite-Integritätsfehler');
        const commissioning = {};
        for (const row of db.prepare(
            "SELECT context, key, value_json FROM kvstore WHERE value_type = 'json'",
        ).iterate()) {
            // Matter.js fills missing credentials with fresh random values if started.
            // Check their presence and validity before any Matter.js write.
            const value = fromJson(row.value_json);
            if (row.context === 'root.commissioning' && ['passcode', 'discriminator'].includes(row.key)) {
                commissioning[row.key] = value;
            }
        }
        if (!Number.isInteger(commissioning.passcode) || !Number.isInteger(commissioning.discriminator)
            || pairingFingerprint(commissioning) !== manifest.pairingFingerprint) {
            throw new StorageError('Matter-Speicher enthält keine gültige Kopplungsidentität');
        }
    } finally {
        db.close();
    }
}

function classify(error, dir) {
    if (error instanceof StorageError) return error;
    if (['EACCES', 'EPERM', 'EROFS'].includes(error?.code)) {
        return new StorageError(`Speicherverzeichnis ${dir} ist nicht beschreibbar (${error.code}). Rechte und Volume prüfen`);
    }
    if (error?.code === 'ENOSPC') return new StorageError(`Speicherverzeichnis ${dir}: Datenträger voll`);
    return new StorageError(
        'Matter-Speicher ist beschädigt oder unvollständig. Die Bridge ändert nichts daran, damit keine Kopplung '
        + 'verloren geht. Datensicherung zurückspielen oder, wenn nie gekoppelt wurde, das Verzeichnis leeren');
}

export async function openStorage(config) {
    const dir = config.storageDir;
    const filesystem = new NodeJsFilesystem(dir);
    let release;
    try {
        await mkdir(dir, { recursive: true, mode: 0o700 });
        // Frueh und mit klarer Meldung: Spaeter wuerde erst das Schreiben des Registers scheitern.
        await access(dir, constants.W_OK);
        try {
            release = await filesystem.directory('instance-lock').lock();
        } catch (error) {
            if (['EACCES', 'EPERM', 'EROFS', 'ENOENT'].includes(error?.code)) throw error;
            throw new StorageError('Speicherverzeichnis ist von einer anderen Instanz belegt. Läuft die Bridge doppelt?');
        }
        const contents = await readdir(dir);
        let manifest;
        if (contents.includes(manifestName)) {
            const path = join(dir, manifestName);
            if (!(await lstat(path)).isFile()) throw new Error('Ungültiges Identitätsregister');
            await access(path, constants.W_OK);
            manifest = JSON.parse(await readFile(path, 'utf8'));
            validateManifest(manifest);
            await inspectDatabase(join(dir, nodeId), manifest);
        } else {
            if (contents.some(name => name !== 'instance-lock' && name !== startupErrorName)) {
                throw new StorageError(
                    `Speicherverzeichnis ist nicht leer, aber ${manifestName} fehlt. Die Bridge überschreibt keine vorhandene `
                    + 'Kopplung. Datensicherung zurückspielen oder, wenn nie gekoppelt wurde, das Verzeichnis leeren');
            }
            manifest = { version: 1, key: randomBytes(32).toString('hex'), allocations: [], codeIssued: false };
        }

        const entityAllocations = manifest.entityAllocations ?? [];
        const numberLimit = firstAdditionalEndpoint - entityAllocations.length;
        const entities = new Map(entityAllocations.flatMap((entry, index) => entry === null ? [] : [
            [entityKey(...entry), firstAdditionalEndpoint - index],
        ]));
        const allocations = new Map(manifest.allocations.map((id, index) => [id, index + 2]));
        const entries = new Map();
        for (const { id } of config.zones) {
            if (allocations.has(-id)) continue;
            if (!allocations.has(id)) {
                const number = manifest.allocations.length + 2;
                if (number > numberLimit) throw new StorageError('Matter-Speicher hat keine freien Endpoint-Nummern');
                allocations.set(id, number);
                manifest.allocations.push(id);
            }
            entries.set(id, { key: derive(manifest.key, `zone:${id}`), number: allocations.get(id) });
        }
        async function persist(next) {
            await replaceJson(dir, manifestName, next).catch(error => { throw classify(error, dir); });
            manifest = next;
        }

        return {
            filesystem,
            entries,
            get functions() {
                return normalizeFunctions(manifest.functionConfig);
            },
            // Abgeleitet vom Instanzschluessel: je Installation stabil, der Schluessel selbst bleibt geheim.
            serialNumber(input) {
                return derive(manifest.key, `serial:${input}`).toUpperCase();
            },
            uniqueId() {
                return derive(manifest.key, 'unique:bridge');
            },
            async retireMissingZones(liveZones) {
                const previousZones = manifest.functionConfig?.zones ?? {};
                // A retained snapshot can predate a newly configured room.
                // Absence only proves deletion after the backend has listed it.
                const retired = new Set(manifest.allocations.filter(id =>
                    id > 0 && Object.hasOwn(previousZones, id) && !Object.hasOwn(liveZones, id)));
                if (retired.size === 0) return;
                // Keep the slots spent so existing Matter automations can never
                // address a different device via the same endpoint number.
                await persist({
                    ...manifest,
                    allocations: manifest.allocations.map(id => retired.has(id) ? -id : id),
                    entityAllocations: (manifest.entityAllocations ?? []).map(entry =>
                        entry && retired.has(entry[1]) ? null : entry),
                });
                for (const id of retired) {
                    entries.delete(id);
                    for (const code of zoneFunctions) entities.delete(entityKey(code, id));
                }
            },
            async reserveEntities(requested) {
                const previous = manifest.entityAllocations ?? [];
                const newAllocations = [...previous];
                for (const { function: code, zoneId } of requested) {
                    if (code !== 'thermostat' && !entities.has(entityKey(code, zoneId))) {
                        newAllocations.push([code, zoneId]);
                    }
                }
                if (newAllocations.length === previous.length) return;
                const lowest = firstAdditionalEndpoint - newAllocations.length + 1;
                if (lowest <= manifest.allocations.length + 1 || lowest < lowestAdditionalEndpoint) {
                    throw new StorageError('Matter-Speicher hat keine freien Endpoint-Nummern für zusätzliche Funktionen');
                }
                await persist({ ...manifest, entityAllocations: newAllocations });
                for (let index = previous.length; index < newAllocations.length; index++) {
                    const [code, id] = newAllocations[index];
                    entities.set(entityKey(code, id), firstAdditionalEndpoint - index);
                }
            },
            entity(code, id) {
                const input = entityKey(code, id);
                const key = derive(manifest.key, `entity:${input}`);
                return { key, number: entities.get(input) };
            },
            async saveFunctions(functionConfig) {
                await persist({ ...manifest, functionConfig });
            },
            async save(node) {
                const fingerprint = pairingFingerprint(node.state.commissioning);
                if (manifest.pairingFingerprint !== undefined && fingerprint !== manifest.pairingFingerprint) {
                    throw new StorageError('Matter-Speicher enthält eine andere Kopplungsidentität');
                }
                await persist({ ...manifest, pairingFingerprint: fingerprint });
            },
            async issueCode(node, output) {
                if (manifest.codeIssued || node.lifecycle.isCommissioned) return;
                const code = node.state.commissioning.pairingCodes.manualPairingCode;
                await persist({ ...manifest, codeIssued: true });
                await output(code);
            },
            release,
        };
    } catch (error) {
        await release?.();
        throw classify(error, dir);
    }
}
