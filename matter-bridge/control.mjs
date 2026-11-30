import { once } from 'node:events';
import { chmod, lstat, unlink } from 'node:fs/promises';
import { createServer } from 'node:net';
import { join } from 'node:path';

const unknownCommand = { ok: false, error: 'unknown_command' };
const controlFailed = { ok: false, error: 'control_failed' };
const requestTimeout = 2000;
const maxRequestBytes = 64;

export async function serveControl(storageDir, handle, warning) {
    // Like health.sock, only remove a stale socket while holding the instance lock.
    const path = join(storageDir, 'control.sock');
    if (Buffer.byteLength(path) > 100) throw new Error('Pfad des Steuer-Sockets zu lang');
    try {
        if (!(await lstat(path)).isSocket()) throw new Error('Kein Steuer-Socket');
        await unlink(path);
    } catch (error) {
        if (error.code !== 'ENOENT') throw error;
    }

    const clients = new Set();
    let pending = Promise.resolve();
    const server = createServer({ allowHalfOpen: true }, socket => {
        clients.add(socket);
        let request = Buffer.alloc(0);
        let received = false;
        let answered = false;
        const timer = setTimeout(() => reply(unknownCommand), requestTimeout);
        function reply(response) {
            if (answered || socket.destroyed) return;
            answered = true;
            clearTimeout(timer);
            socket.end(JSON.stringify(response) + '\n', () => socket.destroy());
        }
        socket.on('error', () => socket.destroy());
        socket.on('close', () => {
            clearTimeout(timer);
            clients.delete(socket);
        });
        socket.on('end', () => {
            if (!received) reply(unknownCommand);
        });
        socket.on('data', chunk => {
            if (answered || received) return;
            const newline = chunk.indexOf(0x0a);
            const lineBytes = newline === -1 ? chunk.length : newline + 1;
            if (request.length + lineBytes > maxRequestBytes) {
                reply(unknownCommand);
                return;
            }
            request = Buffer.concat([request, chunk.subarray(0, lineBytes)]);
            if (newline === -1) return;
            received = true;
            clearTimeout(timer);
            const command = request.toString('utf8', 0, request.length - 1);
            // Serializing commands keeps simultaneous clients from interleaving fabric and window changes.
            pending = pending.then(async () => {
                if (!answered && !socket.destroyed) reply(await handle(command));
            }).catch(() => {
                reply(controlFailed);
                warning('Anfrage am Steuer-Socket fehlgeschlagen');
            });
        });
    });
    async function close() {
        for (const socket of clients) socket.destroy();
        const closed = new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
        await Promise.all([closed, pending]);
    }

    server.listen(path);
    await once(server, 'listening');
    server.on('error', () => warning('Steuer-Socket ist ausgefallen'));
    try {
        await chmod(path, 0o700);
    } catch (error) {
        await close();
        throw error;
    }
    return close;
}
