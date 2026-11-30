import { randomBytes } from 'node:crypto';
import { open, rename, rm } from 'node:fs/promises';
import { join } from 'node:path';

export const startupErrorName = 'last-error.json';

export async function replaceJson(dir, name, value) {
    const temp = join(dir, `.${name}-${randomBytes(8).toString('hex')}.tmp`);
    const file = await open(temp, 'wx', 0o600);
    try {
        try {
            await file.writeFile(JSON.stringify(value) + '\n');
            await file.sync();
        } finally {
            await file.close();
        }
        await rename(temp, join(dir, name));
        const directory = await open(dir, 'r');
        try {
            await directory.sync();
        } finally {
            await directory.close();
        }
    } finally {
        await rm(temp, { force: true });
    }
}
