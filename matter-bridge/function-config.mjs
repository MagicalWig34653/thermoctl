// Der MQTT-Vertrag enthält genau einen vollständigen Satz von Funktionsfreigaben.
export const zoneFunctions = [
    'thermostat', 'window_contact', 'temperature', 'boost', 'sensor_fault', 'window_alarm',
];
export const plantFunctions = ['outdoor_temperature', 'armed'];
export const defaultFunctions = { version: 1, zones: {}, plant: [] };

const maxConfigBytes = 1024 * 1024;
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const validZoneId = id => /^[1-9][0-9]*$/.test(id) && Number.isSafeInteger(Number(id));

// JSON.parse allein unterschlägt doppelte Objektschlüssel. Der Scanner läuft nur über
// syntaktisch bereits gültiges JSON und vergleicht auch unterschiedlich escapte Schlüssel.
function hasDuplicateKeys(json) {
    const stack = [];
    for (const [token, colon] of json.matchAll(/[{}\[\]]|"(?:[^"\\]|\\[\s\S])*"(\s*:)?/g)) {
        if (token === '{' || token === '[') stack.push(new Set());
        else if (token === '}' || token === ']') stack.pop();
        else if (colon) {
            const key = JSON.parse(token.slice(0, -colon.length));
            if (stack.at(-1).has(key)) return true;
            stack.at(-1).add(key);
        }
    }
    return false;
}

export function normalizeFunctions(value) {
    if (!object(value) || Object.keys(value).length !== 3 || value.version !== 1
        || !object(value.zones) || !Array.isArray(value.plant)) return null;
    const lists = [...Object.values(value.zones), value.plant];
    if (!Object.keys(value.zones).every(validZoneId) || !lists.every(list =>
        Array.isArray(list) && list.every(code => typeof code === 'string' && code.length > 0)
        && new Set(list).size === list.length)) return null;
    // Feste Reihenfolge, damit ein erneutes Zustellen derselben Freigaben nichts ändert.
    return {
        version: 1,
        zones: Object.fromEntries(Object.entries(value.zones).map(([id, codes]) =>
            [id, zoneFunctions.filter(code => codes.includes(code))])),
        plant: plantFunctions.filter(code => value.plant.includes(code)),
    };
}

export function parseFunctions(payload, zones) {
    if (payload.length === 0 || payload.length > maxConfigBytes) return null;
    try {
        const json = new TextDecoder('utf-8', { fatal: true }).decode(payload);
        const functions = normalizeFunctions(JSON.parse(json));
        if (!functions || hasDuplicateKeys(json)) return null;
        const known = new Set(zones.map(({ id }) => String(id)));
        functions.zones = Object.fromEntries(Object.entries(functions.zones).filter(([id]) => known.has(id)));
        return functions;
    } catch {
        return null;
    }
}
