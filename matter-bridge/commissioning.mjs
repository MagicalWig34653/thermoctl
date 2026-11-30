import { CommissioningServer, CRYPTO_PBKDF_ITERATIONS_MIN, Crypto, Millis } from '@matter/main';
import { DeviceCommissioner, FabricManager, FailsafeContext, PaseClient, PaseServer, SessionManager } from '@matter/protocol';
import { CommissioningFlowType, DiscoveryCapabilitiesSchema, ManualPairingCodeCodec, QrPairingCodeCodec } from '@matter/types';
import { AdministratorCommissioning } from '@matter/main/clusters/administrator-commissioning';

export class BridgeCommissioning extends CommissioningServer {
    initialize() {
        super.initialize();
        this.reactTo(this.env.get(FabricManager).events.deleted, this.reopenAfterLastFabric);
    }

    initiateCommissioning() {
        // The service prints the initial code once. Matter.js must never print it.
    }

    async handleFabricChange(index, action) {
        if (action !== 'deleted' || this.env.get(FabricManager).length) {
            return super.handleFabricChange(index, action);
        }
        // Matter.js 0.18 schedules ServerNode.erase() on this transition. Keep the bridge
        // identity and let Fabric.leave() clean up the fabric's keys, sessions and stored data.
        await this.context.transaction.lock(this);
        if (this.env.get(FabricManager).length) return super.handleFabricChange(index, action);
        if (this.state.commissioned) {
            this.state.commissioned = false;
            this.events.decommissioned.emit(this.context);
            this.endpoint.lifecycle.decommissioned.emit(this.context);
        }
        this.events.fabricsChanged.emit(index, action);
    }

    async reopenAfterLastFabric() {
        if (this.env.get(FabricManager).length || this.env.get(DeviceCommissioner).isFailsafeArmed) return;
        await this.env.get(DeviceCommissioner).endCommissioning();
        await this.enterCommissionableMode();
    }
}

// Known controller vendor IDs. Other IDs still appear in the status.
const vendorNames = new Map([
    [0x1349, 'Apple'],
    [0x1384, 'Apple'],
    [0x6006, 'Google'],
    [0x134b, 'Home Assistant'],
]);
const windowNotOpen = AdministratorCommissioning.CommissioningWindowStatus.WindowNotOpen;
const failure = error => ({ ok: false, error });

export function commissioningCommands(node, config, mqttConnected, windowDurationMs, entities) {
    const manager = node.env.get(FabricManager);
    const commissioner = node.env.get(DeviceCommissioner);
    let additional;
    let previousPasscode;
    let previousDiscriminator;

    function status() {
        const fabrics = manager.map(({ fabricIndex: index, label, rootVendorId: vendorId }) =>
            ({ index, label, vendorId, vendorName: vendorNames.get(vendorId) ?? null }));
        const commissioned = fabrics.length > 0;
        const open = commissioner.windowStatus !== windowNotOpen;
        const kind = open ? (commissioned ? 'additional' : 'initial') : null;
        let pairing = null;
        if (open) {
            pairing = commissioned ? additional?.pairing ?? null : node.state.commissioning.pairingCodes;
        }
        return {
            ok: true, version: 1, online: node.lifecycle.isOnline, mqttConnected: mqttConnected(),
            port: config.matterPort, zones: config.zones, entities: entities(), commissioned, fabrics,
            window: { open, kind, expiresAt: kind === 'additional' ? additional?.expiresAt ?? null : null },
            pairing,
        };
    }

    async function openWindow() {
        if (!manager.length) {
            if (commissioner.windowStatus === windowNotOpen) {
                await node.act(agent => agent.get(BridgeCommissioning).enterCommissionableMode());
            }
            return;
        }
        if (additional && commissioner.windowStatus !== windowNotOpen) return;
        if (commissioner.windowStatus !== windowNotOpen || commissioner.isFailsafeArmed) {
            throw new Error('Kopplungsfenster ist bereits belegt');
        }
        const crypto = node.env.get(Crypto);
        const initial = node.state.commissioning;
        let passcode;
        do {
            passcode = PaseClient.generateRandomPasscode(crypto);
        } while (passcode === initial.passcode || passcode === previousPasscode);
        let discriminator;
        do {
            discriminator = PaseClient.generateRandomDiscriminator(crypto);
        } while (discriminator === initial.discriminator || discriminator === previousDiscriminator);

        const { vendorId, productId } = node.state.basicInformation;
        const flowType = CommissioningFlowType.Standard;
        const pairing = {
            qrPairingCode: QrPairingCodeCodec.encode([{
                version: 0, vendorId, productId, flowType, discriminator, passcode,
                discoveryCapabilities: DiscoveryCapabilitiesSchema.encode(node.state.network.discoveryCapabilities),
            }]),
            manualPairingCode: ManualPairingCodeCodec.encode({ discriminator, passcode, flowType }),
        };
        const server = await PaseServer.fromPin(node.env.get(SessionManager), passcode, {
            iterations: CRYPTO_PBKDF_ITERATIONS_MIN, salt: crypto.randomBytes(32),
        });
        const window = { pairing, expiresAt: new Date(Date.now() + windowDurationMs).toISOString() };
        additional = window;
        await commissioner.allowEnhancedCommissioning(discriminator, server, {
            byAdministrator: true, timeout: Millis(windowDurationMs),
            onClose: () => {
                if (additional === window) additional = undefined;
            },
        }).catch(error => {
            if (additional === window) additional = undefined;
            throw error;
        });
        previousPasscode = passcode;
        previousDiscriminator = discriminator;
    }

    async function revokeWindow() {
        await commissioner.endCommissioning();
        await node.env.maybeGet(FailsafeContext)?.close();
        await node.env.get(SessionManager).getPaseSession()?.initiateClose();
    }

    async function resetPairing() {
        await revokeWindow();
        for (const fabric of manager.fabrics) await fabric.leave();
        if (manager.length) throw new Error('Fabric nach Reset vorhanden');
        if (commissioner.windowStatus === windowNotOpen) {
            await node.act(agent => agent.get(BridgeCommissioning).enterCommissionableMode());
        }
    }

    return async command => {
        if (command === 'status') return status();
        const target = /^remove-fabric ([0-9]+)$/.exec(command);
        try {
            if (target) {
                const fabric = manager.maybeFor(Number(target[1]));
                if (!fabric) return failure('unknown_fabric');
                if (manager.length === 1) await revokeWindow();
                await fabric.leave();
            } else if (command === 'reset-pairing') {
                await resetPairing();
            } else if (command === 'open-window') {
                await openWindow();
            } else if (command === 'close-window') {
                if (manager.length && commissioner.windowStatus !== windowNotOpen) await revokeWindow();
            } else {
                return failure('unknown_command');
            }
            return status();
        } catch {
            return failure(target ? 'remove_failed' : {
                'reset-pairing': 'reset_failed',
                'open-window': 'open_failed',
                'close-window': 'close_failed',
            }[command]);
        }
    };
}
