// Angaben, an denen ein Matter-Controller erkennt, woher ein Geraet kommt.
import { readFileSync } from 'node:fs';
import { entityKey } from './storage.mjs';

const vendorName = 'thermoctl';
const productName = 'Matter Bridge';
// Matter kennt nur eine Produktseite (ProductURL), keine Hersteller-URL.
const productUrl = 'https://github.com/MagicalWig34653/thermoctl';
// Gesetzt von docker/entrypoint.sh. Ohne den Entrypoint ist nur sicher, dass Node laeuft.
const runtimes = new Map([['addon', 'Home-Assistant-Add-on'], ['docker', 'Docker']]);
const products = {
    thermostat: 'Heizzone',
    window_contact: 'Fensterkontakt',
    temperature: 'Temperatursensor',
    boost: 'Boost-Schalter',
    sensor_fault: 'Störungsmelder',
    window_alarm: 'Fensteralarm',
    outdoor_temperature: 'Außentemperatursensor',
    armed: 'Regelungsstatus',
};

// Die Versionsnummer von thermoctl hat genau eine Quelle: pyproject.toml, eine Ebene ueber der
// Bridge (im Repository wie im Abbild unter /opt). Nicht die Version aus package.json.
export function readVersion() {
    let text;
    try {
        text = readFileSync(new URL('../pyproject.toml', import.meta.url), 'utf8');
    } catch {
        text = '';
    }
    const version = text.match(/^version\s*=\s*"([^"]+)"/m)?.[1];
    if (!version) throw new Error('thermoctl-Versionsnummer fehlt (pyproject.toml neben dem Bridge-Verzeichnis)');
    return version;
}

// Matter verlangt zusaetzlich eine Zahl, die mit jeder Version steigt: 1.2.3 wird 1002003.
export function versionNumber(version) {
    const parts = /^(\d+)\.(\d+)\.(\d+)$/.exec(version)?.slice(1).map(Number);
    const number = parts && parts[0] * 1_000_000 + parts[1] * 1000 + parts[2];
    if (!parts || parts[1] > 999 || parts[2] > 999 || number > 0xffffffff) {
        throw new Error('thermoctl-Versionsnummer hat nicht die Form X.Y.Z');
    }
    return number;
}

export function createIdentity(storage, version, runtime) {
    const software = { softwareVersion: versionNumber(version), softwareVersionString: version };
    return {
        // 0xFFF1 ist die Matter-Test-Hersteller-ID, 0x8000 eine Test-Produkt-ID: Die Bridge ist nicht
        // zertifiziert und behauptet es nicht (Apple: "Add Anyway", Google: Test-VID im Entwicklerkonto).
        root: {
            nodeLabel: 'thermoctl',
            vendorName,
            vendorId: 0xfff1,
            productName,
            productLabel: productName,
            productId: 0x8000,
            productUrl,
            serialNumber: storage.serialNumber('bridge'),
            // Gilt nur fuer neue Installationen: Eine gespeicherte uniqueId hat in Matter.js Vorrang.
            uniqueId: storage.uniqueId(),
            hardwareVersion: 1,
            hardwareVersionString: runtimes.get(runtime) ?? 'Node.js',
            ...software,
        },
        bridged: (code, zoneId) => ({
            vendorName,
            productName: products[code],
            serialNumber: storage.serialNumber(entityKey(code, zoneId)),
            ...software,
        }),
    };
}
