import { mkdir, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { readConfig } from './config.mjs';
import { info, redactPairing, routeMatterLogsToStderr, warning } from './log.mjs';
import { replaceJson, startupErrorName } from './storage-files.mjs';

// Gilt fuer alles, was Matter.js und SQLite unter dem Speicherverzeichnis anlegen (Fabric-Schluessel).
process.umask(0o077);
let stop;
let stopping = false;
let storageDir = process.env.MATTER_BRIDGE_STORAGE_DIR;

function shutdown() {
    stopping = true;
    if (!stop) return;
    const close = stop;
    stop = undefined;
    void close().catch(() => {
        warning('Matter-Bridge konnte nicht vollständig beendet werden');
        process.exitCode = 1;
    });
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);

try {
    const config = readConfig();
    storageDir = config.storageDir;
    const { Boot, Logger } = await import('@matter/main');
    await Boot.ready;
    // Eigene Meldungen der Bridge folgen LOG_LEVEL (Standard info). Matter.js ist laut genug:
    // dort gilt bei info nur warn. Den Kopplungscode gibt Matter.js nie aus (service.mjs ersetzt
    // initiateCommissioning), die Bridge schreibt ihn selbst genau einmal.
    routeMatterLogsToStderr(Logger);
    Logger.level = config.logLevel === 'info' ? 'warn' : config.logLevel;
    const { startBridge } = await import('./service.mjs');
    const { serveHealth } = await import('./health.mjs');
    const bridge = await startBridge(config, {
        warning,
        info: ['error', 'warn'].includes(config.logLevel) ? () => {} : info,
        output: code => new Promise((resolve, reject) => {
            process.stdout.write(`Matter-Kopplungscode: ${code}\n`, error => error ? reject(error) : resolve());
        }),
    });
    try {
        const closeHealth = await serveHealth(config.storageDir, bridge.healthy, warning);
        stop = async () => {
            try {
                await closeHealth();
            } finally {
                await bridge.close();
            }
        };
    } catch {
        await bridge.close();
        throw new Error('Healthcheck-Socket konnte nicht geöffnet werden. Speicherpfad und Rechte prüfen');
    }
    try {
        await rm(join(storageDir, startupErrorName), { force: true });
    } catch {
        await stop();
        throw new Error('Die gespeicherte Matter-Startfehlermeldung konnte nicht entfernt werden');
    }
    info(`Matter-Bridge gestartet (${config.zones.length} Zone${config.zones.length === 1 ? '' : 'n'}, Port ${config.matterPort})`);
    if (stopping) shutdown();
} catch (error) {
    const message = redactPairing(error?.message ?? 'Matter-Bridge konnte nicht gestartet werden');
    warning(message);
    if (storageDir?.trim()) {
        try {
            await mkdir(storageDir, { recursive: true, mode: 0o700 });
            await replaceJson(storageDir, startupErrorName, { at: new Date().toISOString(), message });
        } catch {
            warning('Matter-Startfehlermeldung konnte nicht gespeichert werden');
        }
    }
    process.exitCode = 1;
}
