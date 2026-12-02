// Isolated authenticated MQTT broker for thermoctl's external Zigbee2MQTT test.
import { once } from 'node:events';
import { createServer } from 'node:net';
import { Aedes } from 'aedes';

const broker = await Aedes.createBroker();
broker.authenticate = (_client, username, password, callback) => {
    callback(null, username === 'zigbee-test' && password?.toString() === 'test-only');
};
const server = createServer(broker.handle);
server.listen(Number(process.argv[2] ?? 0), '127.0.0.1');
await once(server, 'listening');
console.log(server.address().port);
