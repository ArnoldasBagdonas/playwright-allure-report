'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { createInterface } = require('node:readline');
const { ReadStream } = require('node:tty');
const { pathToFileURL } = require('node:url');
const { setTimeout: delay } = require('node:timers/promises');

const checkout = path.resolve(__dirname, '..');
const configFile = '.devcontainer/devcontainer.json';
const localConfig = '.devcontainer/compose.local.yaml';
const loginFile = '.bench/router-login.txt';
const loginTarget = '/run/edge-qa-login';
const wifiCredentials = '.bench/wifi-credentials.json';
const workspace = '/workspaces/playwright-allure-report';
const usbRoot = '/sys/bus/usb/devices';
const usbSlot = /^\d+-\d+(\.\d+)*$/;
const usbId = /^[a-f0-9]{4}:[a-f0-9]{4}$/i;
const protectedClasses = new Set(['03', '08', '09', '0e']);

function windowsText(buffer) {
    return buffer.includes(0)
        ? buffer.toString('utf16le').replace(/^\uFEFF/, '').trim()
        : buffer.toString('utf8').replace(/^\uFEFF/, '').trim();
}

function run(args, { env = process.env, stream = false, missing = false, input } = {}) {
    const [program, ...parameters] = args;
    const result = spawnSync(program, parameters, {
        cwd: checkout, env, input, windowsHide: true,
        stdio: stream ? 'inherit' : [input === undefined ? 'ignore' : 'pipe', 'pipe', 'pipe'],
        timeout: stream ? undefined : 45_000,
    });
    if (result.error) throw new Error(`${program}: ${result.error.message}`);
    if (result.status !== 0) {
        if (missing && result.status === 1) return '';
        const details = result.stderr ? windowsText(result.stderr) || windowsText(result.stdout) : '';
        throw new Error(`${program} ${parameters[0] || ''} failed${details ? `: ${details}` : ''}`);
    }
    return result.stdout ? windowsText(result.stdout) : '';
}

function wslDistribution(output, preferred) {
    const distributions = output.split(/\r?\n/).flatMap(line => {
        const match = /^\s*(\*?)\s*(.+?)\s{2,}\S.*?\s{2,}([12])\s*$/.exec(line);
        return match ? [{ default: match[1] === '*', name: match[2], version: match[3] }] : [];
    });
    const distro = distributions.find(item => preferred ? item.name === preferred : item.default);
    if (!distro || distro.version !== '2' || /^docker-desktop(?:$|-)/i.test(distro.name)) {
        throw new Error('Select your Ubuntu WSL 2 distribution as the default or set EDGE_QA_WSL_DISTRO.');
    }
    return distro.name;
}

function linuxHost() {
    const distro = process.platform === 'win32'
        ? wslDistribution(run(['wsl.exe', '--list', '--verbose']), process.env.EDGE_QA_WSL_DISTRO)
        : '';
    const exec = (args, options) => run(distro ? ['wsl.exe', '--distribution', distro, '--exec', ...args] : args, options);
    const unc = /^\\\\(?:wsl\.localhost|wsl\$)\\([^\\]+)(\\.*)$/i.exec(checkout);
    if (unc && unc[1].toLowerCase() !== distro.toLowerCase()) {
        throw new Error(`Open this checkout with WSL distribution ${unc[1]}.`);
    }
    const root = !distro ? checkout
        : unc ? unc[2].replace(/\\/g, '/') : exec(['wslpath', '-a', '-u', checkout]);
    const docker = (args, options) => distro
        ? run(['wsl.exe', '--distribution', distro, '--cd', root, '--exec', 'docker', ...args], options)
        : exec(['docker', ...args], options);
    const endpoint = process.env.DOCKER_HOST && !distro
        ? process.env.DOCKER_HOST
        : docker(['context', 'inspect', '--format', '{{.Endpoints.docker.Host}}']);
    if (!endpoint.startsWith('unix://') || /docker desktop/i.test(docker(['info', '--format', '{{.OperatingSystem}}']))) {
        throw new Error('Use Docker Engine on Ubuntu or inside the selected Ubuntu WSL 2 distribution for device passthrough.');
    }
    return { distro, root, exec, docker };
}

function linuxIO(host) {
    function query(program, file, ...args) {
        return host.exec(['env', 'LC_ALL=C', program, ...args, file], { missing: true });
    }
    function local(action, fallback) {
        try {
            return action();
        } catch (error) {
            if (error.code === 'ENOENT') return fallback;
            throw error;
        }
    }
    return {
        names: file => host.distro ? query('ls', file, '-1').split('\n').filter(Boolean)
            : local(() => fs.readdirSync(file), []),
        read: file => host.distro ? query('cat', file)
            : local(() => fs.readFileSync(file, 'utf8').trim(), ''),
        real: file => host.distro ? query('readlink', file, '-e')
            : local(() => fs.realpathSync(file), ''),
        gid: file => {
            if (host.distro) {
                const match = /^character special file:(\d+)$/.exec(query('stat', file, '-Lc', '%F:%g'));
                return match ? Number(match[1]) : null;
            }
            const stat = local(() => fs.statSync(file), null);
            return stat?.isCharacterDevice() ? stat.gid : null;
        },
    };
}

function linuxDevices(io, requestedIds) {
    const tty = io.names('/sys/class/tty').filter(name => /^tty(?:ACM|USB)\d+$/.test(name))
        .map(name => ({ name, device: io.real(`/sys/class/tty/${name}/device`) }));
    return io.names(usbRoot).filter(name => usbSlot.test(name)).sort().flatMap(slot => {
        const directory = `${usbRoot}/${slot}`;
        const attr = name => io.read(`${directory}/${name}`);
        const id = `${attr('idVendor')}:${attr('idProduct')}`.toLowerCase();
        if (!usbId.test(id)) return [];
        const classes = [attr('bDeviceClass'), ...io.names(directory)
            .filter(name => name.startsWith(`${slot}:`))
            .map(name => attr(`${name}/bInterfaceClass`))];
        if (classes.some(value => protectedClasses.has(value))) return [];
        if (requestedIds ? !requestedIds.has(id) : attr('removable') !== 'removable') return [];
        const bus = attr('busnum');
        const address = attr('devnum');
        const real = io.real(directory);
        if (!real || !/^\d{1,3}$/.test(bus) || !/^\d{1,3}$/.test(address)) return [];
        const serial = tty.filter(port => port.device.startsWith(`${real}/`))
            .map(port => `/dev/${port.name}`);
        return [{
            slot, id, serial,
            label: attr('product') || attr('manufacturer') || 'USB device',
            usb: `/dev/bus/usb/${bus.padStart(3, '0')}/${address.padStart(3, '0')}`,
        }];
    });
}

function powershell(script, options) {
    return run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], options);
}

function windowsDevices() {
    const { Devices: devices } = JSON.parse(run(['usbipd.exe', 'state']));
    const candidates = devices.filter(device => usbSlot.test(device.BusId)
        && /^USB\\VID_[0-9a-f]{4}&PID_[0-9a-f]{4}/i.test(device.InstanceId)
        && !/\b(hid|hub|keyboard|mouse|touchpad|storage|mass storage|fingerprint|card reader|integrated|internal|camera|disk drive)\b/i.test(device.Description));
    if (!candidates.length) return [];
    const usbIds = JSON.stringify(candidates.map(device => device.InstanceId));
    const env = { ...process.env, EDGE_QA_USB_INSTANCE_IDS: usbIds };
    const properties = JSON.parse(powershell(`
        [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
        $ids = @(ConvertFrom-Json -InputObject $env:EDGE_QA_USB_INSTANCE_IDS)
        $keys = @('DEVPKEY_Device_RemovalPolicyDefault', 'DEVPKEY_Device_RemovalPolicy', 'DEVPKEY_Device_Capabilities', 'DEVPKEY_Device_Class')
        $devices = @(foreach ($id in $ids) {
            $p = @{}
            Get-PnpDeviceProperty -InstanceId $id -KeyName $keys -ErrorAction SilentlyContinue |
                ForEach-Object { $p[$_.KeyName] = $_.Data }
            [pscustomobject]@{ Id = $id; Properties = $p }
        })
        ConvertTo-Json -InputObject $devices -Depth 4 -Compress
    `, { env }));
    const byId = new Map(properties.map(device => [device.Id.toUpperCase(), device.Properties]));
    return candidates.flatMap(device => {
        const props = byId.get(device.InstanceId.toUpperCase()) || {};
        const policies = [props.DEVPKEY_Device_RemovalPolicyDefault, props.DEVPKEY_Device_RemovalPolicy];
        const blockedClass = /^(HIDClass|Keyboard|Mouse|DiskDrive|Volume|Camera|Image|USBHub)$/i.test(props.DEVPKEY_Device_Class);
        const removable = policies.some(policy => policy === 2 || policy === 3)
            || (device.ClientIPAddress && (props.DEVPKEY_Device_Capabilities & 4) !== 0);
        if (!removable || policies.includes(1) || blockedClass) return [];
        const [, vendor, product] = /VID_([0-9a-f]{4})&PID_([0-9a-f]{4})/i.exec(device.InstanceId);
        return [{
            slot: device.BusId, id: `${vendor}:${product}`.toLowerCase(),
            label: device.Description || 'USB device',
            shared: Boolean(device.PersistedGuid), attached: Boolean(device.ClientIPAddress),
            expectsSerial: /serial|uart|\bcom\d+|ftdi|cp210|ch34/i.test(device.Description),
        }];
    });
}

async function confirmDevices(devices) {
    if (!devices.length) {
        console.log('No eligible removable USB dongles found.');
        return [];
    }
    // Some Windows Make builds do not give recipes a usable console stdin.
    const input = process.platform === 'win32' && !process.stdin.isTTY && process.stdout.isTTY
        ? new ReadStream(fs.openSync('\\\\.\\CONIN$', 'r')) : process.stdin;
    const reader = createInterface({ input, crlfDelay: Infinity });
    const answers = reader[Symbol.asyncIterator]();
    const approved = [];
    try {
        for (const device of devices) {
            const label = device.label.replace(/[\p{Cc}\p{Cf}]/gu, ' ');
            while (true) {
                process.stdout.write(`Pass ${label} (${device.id}, ${device.slot}) to the devcontainer? [Y/n] `);
                const { value, done } = await answers.next();
                if (done) throw new Error('USB selection ended before all devices were confirmed.');
                const answer = value.trim().toLowerCase();
                if (answer === '' || answer === 'y' || answer === 'yes') {
                    approved.push(device);
                    break;
                }
                if (answer === 'n' || answer === 'no') break;
            }
        }
        return approved;
    } finally {
        reader.close();
        if (input !== process.stdin) input.destroy();
    }
}

function attachWindows(approved, distro, attached) {
    for (const device of approved) {
        if (device.attached) continue;
        if (!device.shared) {
            console.log(`Windows may ask to share ${device.slot} with WSL 2.`);
            powershell(`
                $ErrorActionPreference = 'Stop'
                $exe = (Get-Command usbipd.exe -CommandType Application).Source
                $process = Start-Process -FilePath $exe -ArgumentList @('bind', '--busid', $env:EDGE_QA_USB_BUS_ID) -Verb RunAs -Wait -PassThru
                exit $process.ExitCode
            `, { env: { ...process.env, EDGE_QA_USB_BUS_ID: device.slot }, stream: true });
        }
        run(['usbipd.exe', 'attach', '--wsl', distro, '--busid', device.slot]);
        attached.push(device.slot);
    }
}

async function resolveDevices(io, approved, distro) {
    if (!approved.length) return [];
    const ids = new Set(approved.map(device => device.id));
    if (distro && ids.size !== approved.length) {
        throw new Error('Approve one device per USB vendor/product ID on Windows.');
    }
    const find = visible => approved.map(device => {
        const matches = visible.filter(item => item.id === device.id && (distro || item.slot === device.slot));
        if (matches.length > 1) throw new Error(`More than one attached Linux device matches ${device.id}.`);
        return matches[0];
    });
    for (let attempt = 0; attempt < (distro ? 10 : 1); attempt++) {
        const visible = find(linuxDevices(io, distro ? ids : undefined));
        if (visible.every((device, index) => device && io.gid(device.usb) !== null
            && (!approved[index].expectsSerial || device.serial.length))) return visible;
        await delay(500);
    }
    throw new Error('An approved USB device did not appear on the Docker host. Check the connection and rerun make devcontainer.');
}

function deviceSettings(devices, io) {
    const serial = devices.flatMap(device => device.serial);
    if (serial.length > 1) throw new Error('Approve only one USB serial port for /dev/edge-router.');
    const paths = devices.map(device => [device.usb, device.usb]);
    if (serial.length) paths.push([serial[0], '/dev/edge-router']);
    const groups = new Set();
    const mappings = paths.map(([source, target]) => {
        const gid = io.gid(source);
        if (gid === null) throw new Error(`An approved device is unavailable on the Docker host: ${source}`);
        if (gid !== 0) groups.add(String(gid));
        return { source, target, permissions: 'rwm' };
    });
    return { mappings, groups: [...groups] };
}

function folderUri(host) {
    const parent = host.distro ? `wsl+${encodeURIComponent(host.distro)}` : '';
    const config = {
        $mid: 1, scheme: parent ? 'vscode-remote' : 'file', authority: parent,
        path: parent ? path.posix.join(host.root, configFile) : path.join(host.root, configFile),
    };
    const launch = { hostPath: host.root, localDocker: !parent, configFile: config };
    const authority = Buffer.from(JSON.stringify(launch), 'utf8').toString('hex');
    return `vscode-remote://dev-container+${authority}${parent ? `@${parent}` : ''}${workspace}`;
}

function codeCli() {
    const program = path.dirname(process.execPath);
    const app = 'resources/app/out/cli.js';
    const candidates = [
        process.resourcesPath && path.join(process.resourcesPath, 'app/out/cli.js'),
        path.join(program, app),
        ...fs.readdirSync(program).filter(name => /^[a-f0-9]{9,40}$/i.test(name))
            .map(name => path.join(program, name, app)),
    ];
    const cli = candidates.find(file => file && fs.existsSync(file));
    if (!cli) throw new Error('Use the desktop VS Code installation to run make devcontainer.');
    return cli;
}

function loginMount() {
    if (!fs.statSync(path.join(checkout, loginFile), { throwIfNoEntry: false })?.isFile()) return null;
    return { type: 'bind', source: `../${loginFile}`, target: loginTarget,
        read_only: true, bind: { create_host_path: false } };
}

function qaContainers(host, all = false) {
    return host.docker(['ps', all ? '-aq' : '-q', '--filter', `label=devcontainer.local_folder=${host.root}`,
        '--filter', 'label=com.docker.compose.service=qa']).split('\n').filter(Boolean);
}

function hasActiveDutTests(host, id) {
    return /python\S*\s+-m\s+(pytest|scripts\.(run_dut_tests|journey_report))\b/
        .test(host.docker(['top', id, '-eo', 'pid,args']));
}

function addBenchWifiProfile(host, role) {
    const keyfile = host.exec(['nmcli', '--offline', 'connection', 'add', 'type', 'wifi', 'ifname', role.interface,
        'con-name', role.name, 'autoconnect', 'yes', 'connection.autoconnect-retries', '0',
        'ssid', role.ssid, 'mode', role.mode, 'ipv6.method', 'disabled',
        '802-11-wireless.cloned-mac-address', 'permanent', 'wifi-sec.key-mgmt', 'wpa-psk', ...role.ip]);
    // A runtime NetworkManager profile keeps the key available to reconnect after DUT reboots.
    // Send it over stdin and D-Bus, away from shell arguments and connection files in the checkout.
    const addUnsavedProfile = `
import json
import sys
import gi

gi.require_version("NM", "1.0")
from gi.repository import Gio, GLib, NM

data = json.load(sys.stdin)
keyfile = GLib.KeyFile.new()
keyfile.load_from_data(data["keyfile"], len(data["keyfile"].encode()), GLib.KeyFileFlags.NONE)
profile = NM.keyfile_read(keyfile, "/", NM.KeyfileHandlerFlags.NONE)
profile.get_setting_wireless_security().set_property("psk", data["passphrase"])
bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
bus.call_sync("org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager/Settings",
              "org.freedesktop.NetworkManager.Settings", "AddConnectionUnsaved",
              GLib.Variant.new_tuple(profile.to_dbus(NM.ConnectionSerializationFlags.ALL)),
              GLib.VariantType.new("(o)"), Gio.DBusCallFlags.NONE, 15000, None)
`;
    host.exec(['/usr/bin/python3', '-c', addUnsavedProfile],
        { input: JSON.stringify({ keyfile, passphrase: role.key }) });
}

function configureBenchReceivers(host, receiver, wifi, wirelessAddress) {
    // Bind both receiver sockets within this VRF so the client sees their replies as remote traffic.
    const vrf = 'edgeqa-rx';
    const prefixLength = wifi.bench_ap_ipv4.split('/')[1];
    const ethernet = receiver.ethernet_interface;
    const direct = receiver.direct_ethernet;
    const wiredAddress = direct ? ['manual', 'ipv4.addresses', `${direct.receiver_ipv4}/${direct.host_ipv4.split('/')[1]}`]
        : ['auto', 'ipv4.ignore-auto-dns', 'yes'];
    const profiles = [
        { name: 'edge-qa-receiver-vrf', device: vrf, type: 'vrf',
          settings: ['table', '7341', 'ipv4.method', 'disabled'] },
        { name: 'edge-qa-receiver-ethernet', device: 'edgeqa-rxa', type: 'macvlan',
          settings: ['dev', ethernet, 'mode', 'bridge', 'connection.controller', vrf, 'connection.port-type', 'vrf',
              'ipv4.method', ...wiredAddress, 'ipv4.never-default', 'yes'] },
        { name: 'edge-qa-receiver-wifi', device: 'edgeqa-rxb', type: 'macvlan',
          settings: ['dev', wifi.bench_ap_interface, 'mode', 'bridge', 'connection.controller', vrf, 'connection.port-type', 'vrf',
              'ipv4.method', 'manual', 'ipv4.addresses', `${wirelessAddress}/${prefixLength}`, 'ipv4.never-default', 'yes'] },
    ];
    if (direct) {
        const name = 'edge-qa-direct-ethernet';
        const activeEthernet = host.exec(['nmcli', '-g', 'GENERAL.CONNECTION', 'device', 'show', ethernet]);
        if (activeEthernet && activeEthernet !== '--' && activeEthernet !== name) {
            throw new Error(`The dedicated Ethernet interface ${ethernet} is already in use by ${activeEthernet}.`);
        }
        profiles.unshift({ name, device: ethernet, type: '802-3-ethernet',
            settings: ['ipv4.method', 'manual', 'ipv4.addresses', direct.host_ipv4, 'ipv4.never-default', 'yes',
                'connection.autoconnect-priority', '50'] });
    }
    const names = host.exec(['nmcli', '-t', '--escape', 'no', '-f', 'NAME', 'connection', 'show']).split('\n');
    const active = host.exec(['nmcli', '-t', '--escape', 'no', '-f', 'NAME', 'connection', 'show', '--active']).split('\n');
    for (const profile of profiles) {
        if (names.includes(profile.name)) {
            const recorded = host.exec(['nmcli', '-g', 'connection.interface-name,connection.type', 'connection', 'show', 'id', profile.name]);
            if (recorded !== `${profile.device}\n${profile.type}`) throw new Error(`NetworkManager profile ${profile.name} belongs to another device.`);
        } else {
            host.exec(['nmcli', 'connection', 'add', 'save', 'no', 'type', profile.type, 'ifname', profile.device,
                'con-name', profile.name, 'ipv6.method', 'disabled', ...profile.settings]);
        }
        if (!active.includes(profile.name)) host.exec(['nmcli', '--wait', '35', 'connection', 'up', 'id', profile.name]);
    }
}

function configureBenchWifi(host, io, approved, { reconnect = false } = {}) {
    const profilePath = path.join(checkout, '.bench/bench.json');
    if (!fs.existsSync(profilePath)) return;
    const profile = JSON.parse(fs.readFileSync(profilePath, 'utf8'));
    const uplink = profile.wifi_uplink;
    const peer = profile.dut_ap_client;
    if (!uplink?.ssid || !peer?.ssid || !peer.bind_to_interface) return;
    const credentialsPath = path.join(checkout, wifiCredentials);
    if (!fs.existsSync(credentialsPath)) {
        console.log(`Bench Wi-Fi setup needs private WPA2 credentials in ${wifiCredentials}.`);
        return;
    }
    const credentials = fs.statSync(credentialsPath);
    if (!credentials.isFile() || (process.platform !== 'win32' && credentials.mode & 0o077)) {
        throw new Error(`Restrict ${wifiCredentials} to the bench user before setting up Wi-Fi.`);
    }
    let apKey, clientKey;
    try {
        ({ bench_ap_passphrase: apKey, dut_ap_passphrase: clientKey } =
            JSON.parse(fs.readFileSync(credentialsPath, 'utf8')));
    } catch {
        throw new Error(`Invalid Wi-Fi credentials file: ${wifiCredentials}`);
    }
    const listeners = profile.test_service.https_listeners;
    const receiver = listeners.isolated_receiver;
    const hotspotCidr = uplink.bench_ap_ipv4 || `${listeners.bind_ipv4.alternate}/24`;
    const stationIp = peer.station_ipv4 ? ['manual', 'ipv4.addresses', peer.station_ipv4, 'ipv4.gateway', peer.dns_and_gateway_ipv4]
        : ['auto'];
    const dhcpRange = uplink.dhcp_range ? ['ipv4.shared-dhcp-range', uplink.dhcp_range] : [];
    const channel = uplink.channel ? ['802-11-wireless.channel', String(uplink.channel)] : [];
    const roles = [
        { interface: uplink.bench_ap_interface, name: `edge-qa-uplink-${uplink.bench_ap_interface}`, ssid: uplink.ssid, key: apKey, mode: 'ap',
          ip: ['ipv4.method', 'shared', 'ipv4.addresses', hotspotCidr, ...dhcpRange,
              '802-11-wireless.band', 'bg', ...channel, 'wifi-sec.proto', 'rsn', 'wifi-sec.pairwise', 'ccmp',
              'wifi-sec.group', 'ccmp', 'wifi-sec.pmf', '1'] },
        { interface: peer.wifi_interface, name: `edge-qa-client-${peer.wifi_interface}`, ssid: peer.ssid, key: clientKey, mode: 'infrastructure',
          ip: ['ipv4.method', ...stationIp, 'ipv4.route-metric', '30000', 'ipv4.ignore-auto-dns', 'yes',
              '802-11-wireless.bssid', peer.expected_dut_ap_bssid] },
    ];
    if (roles[0].interface === roles[1].interface) throw new Error('Choose a different USB adapter for each Wi-Fi role.');
    if (qaContainers(host).some(id => hasActiveDutTests(host, id))) {
        throw new Error('A DUT test is running. Let it finish before changing the bench Wi-Fi links.');
    }
    const approvedUsbPaths = approved.map(device => io.real(`${usbRoot}/${device.slot}`)).filter(Boolean);
    for (const role of roles) {
        const radio = /^[a-zA-Z0-9_.-]+$/.test(role.interface || '')
            ? io.real(`/sys/class/net/${role.interface}/device`) : '';
        if (!approvedUsbPaths.some(usb => radio.startsWith(`${usb}/`))) {
            throw new Error(`The selected ${role.mode} interface ${role.interface} is not an approved USB adapter.`);
        }
        if (typeof role.key !== 'string' || /[\r\n\0]/.test(role.key) ||
            !(/^[0-9a-f]{64}$/i.test(role.key) || (role.key.length >= 8 && role.key.length <= 63))) {
            throw new Error(`A valid WPA2 passphrase for ${role.name} is required in ${wifiCredentials}.`);
        }
        const active = host.exec(['nmcli', '-g', 'GENERAL.CONNECTION', 'device', 'show', role.interface]);
        if (active && active !== '--' && active !== role.name) {
            throw new Error(`The USB interface ${role.interface} is already in use by ${active}.`);
        }
        role.active = !reconnect && active === role.name &&
            host.exec(['nmcli', '-g', '802-11-wireless.ssid', 'connection', 'show', 'id', role.name]) === role.ssid;
    }
    if (receiver) {
        const ethernet = receiver.ethernet_interface;
        const link = /^[a-zA-Z0-9_.-]+$/.test(ethernet || '') ? io.real(`/sys/class/net/${ethernet}/device`) : '';
        if (!link || roles.some(role => role.interface === ethernet) ||
            !approvedUsbPaths.some(usb => link.startsWith(`${usb}/`))) {
            throw new Error('The receiver needs its own approved USB Ethernet interface.');
        }
        if (!uplink.bench_ap_ipv4?.includes('/') || !uplink.dhcp_range || !listeners.bind_ipv4.alternate) {
            throw new Error('Configure the hotspot address, DHCP range and alternate receiver address for the isolated bench.');
        }
    }
    const profiles = host.exec(['nmcli', '-t', '--escape', 'no', '-f', 'NAME', 'connection', 'show']).split('\n');
    const created = [];
    try {
        for (const role of roles) {
            if (role.active) continue;
            if (profiles.includes(role.name)) {
                if (host.exec(['nmcli', '-g', 'connection.interface-name', 'connection', 'show', 'id', role.name]) !== role.interface) {
                    throw new Error(`NetworkManager profile ${role.name} belongs to another interface.`);
                }
                host.exec(['nmcli', 'connection', 'delete', 'id', role.name]);
            }
            addBenchWifiProfile(host, role);
            created.push(role.name);
            host.exec(['nmcli', '--wait', '35', 'connection', 'up', 'id', role.name, 'ifname', role.interface]);
        }
    } catch (failure) {
        for (const name of created.reverse()) {
            try {
                host.exec(['nmcli', 'connection', 'delete', 'id', name]);
            } catch (error) {
                console.error(`Could not remove bench Wi-Fi profile ${name}: ${error.message}`);
            }
        }
        throw failure;
    }
    if (receiver) configureBenchReceivers(host, receiver, uplink, listeners.bind_ipv4.alternate);
    console.log(`Bench Wi-Fi ready. Upstream AP: ${roles[0].interface}. DUT AP client: ${roles[1].interface}.`);
}

function setupContainer(host, devices) {
    const filename = path.join(checkout, localConfig);
    const previous = fs.existsSync(filename) ? fs.readFileSync(filename, 'utf8') : null;
    const deviceEntries = devices.mappings.map(({ source, target, permissions }) => `${source}:${target}:${permissions}`);
    const qa = { devices: deviceEntries, group_add: devices.groups };
    const login = loginMount();
    if (login) qa.volumes = [login];
    const generated = JSON.stringify({ services: { qa } }, null, 2) + '\n';
    const ids = qaContainers(host, true);
    if (ids.length > 1) throw new Error('More than one QA container is registered for this checkout.');
    const active = ids[0] ? JSON.parse(host.docker(['inspect', ids[0]]))[0] : null;
    const sameDevices = active && JSON.stringify((active.HostConfig.Devices || []).map(device => ({
        source: device.PathOnHost, target: device.PathInContainer, permissions: device.CgroupPermissions,
    }))) === JSON.stringify(devices.mappings);
    const missingGroups = active && devices.groups.some(gid => !(active.HostConfig.GroupAdd || []).includes(gid));
    const activeLogin = active?.Mounts.find(mount => mount.Destination === loginTarget);
    const sameLogin = login ? activeLogin?.Source === path.posix.join(host.root, loginFile) && activeLogin.RW === false
        : !activeLogin;
    const labels = active?.Config.Labels || {};
    const configFiles = labels['com.docker.compose.project.config_files']?.split(',') || [];
    const oldUsbConfig = path.posix.join(host.root, '.devcontainer/compose.usb.yaml');
    const recreate = active && (!sameDevices || missingGroups || !sameLogin || configFiles.includes(oldUsbConfig));
    const composeFiles = ['.devcontainer/compose.yaml', localConfig];
    const args = ['compose', ...composeFiles.flatMap(file => ['-f', file])];
    if (recreate) {
        if (active.State.Running && hasActiveDutTests(host, active.Id)) {
            throw new Error('A DUT test is running. Let it finish before changing the bench mappings.');
        }
        const project = labels['com.docker.compose.project'];
        const original = composeFiles.map(file => path.posix.join(host.root, file));
        if (!project || !original.every(file => configFiles.includes(file))) {
            throw new Error('VS Code could not identify the existing QA Compose configuration. Rebuild the devcontainer once.');
        }
        const extras = configFiles.filter(file => file !== oldUsbConfig && !original.includes(file));
        args.push('--project-name', project, ...extras.flatMap(file => ['-f', file]));
    }
    const temporary = `${filename}.${process.pid}.tmp`;
    fs.writeFileSync(temporary, generated, { mode: 0o600, flag: 'wx' });
    fs.renameSync(temporary, filename);
    try {
        host.docker([...args, 'config', '--quiet']);
        if (recreate) {
            console.log('Applying the bench mappings to the existing QA devcontainer.');
            host.docker([...args, 'up', '--detach', '--no-build', '--no-deps', 'qa'], { stream: true });
        }
    } catch (error) {
        if (previous === null) fs.unlinkSync(filename);
        else fs.writeFileSync(filename, previous);
        throw error;
    }
}

async function main() {
    if (process.platform !== 'win32' && (fs.existsSync('/.dockerenv') || fs.existsSync('/run/.containerenv'))) {
        throw new Error('Run make devcontainer from the host terminal.');
    }
    const host = linuxHost();
    const io = linuxIO(host);
    if (process.argv.includes('--configure-bench-wifi')) {
        const ids = qaContainers(host);
        if (ids.length !== 1) throw new Error('Open the existing QA devcontainer with the approved USB devices first.');
        const running = JSON.parse(host.docker(['inspect', ids[0]]))[0];
        const allowed = new Set((running.HostConfig.Devices || []).map(device => device.PathOnHost));
        configureBenchWifi(host, io, linuxDevices(io).filter(device => allowed.has(device.usb)), { reconnect: true });
        return;
    }
    const cli = codeCli();
    const approved = await confirmDevices(host.distro ? windowsDevices() : linuxDevices(io));
    const attached = [];
    try {
        if (host.distro) attachWindows(approved, host.distro, attached);
        const devices = await resolveDevices(io, approved, host.distro);
        setupContainer(host, deviceSettings(devices, io));
        try {
            configureBenchWifi(host, io, devices);
        } catch (error) {
            console.error(`Bench Wi-Fi setup could not finish: ${error.message}`);
        }
    } catch (error) {
        for (const slot of attached.reverse()) {
            try {
                run(['usbipd.exe', 'detach', '--busid', slot]);
            } catch (detachError) {
                console.error(`Could not detach USB device ${slot}: ${detachError.message}`);
            }
        }
        throw error;
    }
    console.log(`Opening the QA devcontainer with ${approved.length} approved USB device(s).`);
    run([process.execPath, cli, '--reuse-window', '--folder-uri', folderUri(host)]);
}

if (require.main === module) {
    main().catch(error => {
        console.error(error.message);
        process.exitCode = 1;
    });
}

module.exports = { deviceSettings, folderUri, linuxDevices, resolveDevices, wslDistribution };
