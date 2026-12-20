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

function run(args, { env = process.env, stream = false, missing = false } = {}) {
    const [program, ...parameters] = args;
    const result = spawnSync(program, parameters, {
        cwd: checkout, env, windowsHide: true,
        stdio: stream ? 'inherit' : ['ignore', 'pipe', 'pipe'],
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

function setupContainer(host, devices) {
    const filename = path.join(checkout, localConfig);
    const previous = fs.existsSync(filename) ? fs.readFileSync(filename, 'utf8') : null;
    const deviceEntries = devices.mappings.map(({ source, target, permissions }) => `${source}:${target}:${permissions}`);
    const qa = { devices: deviceEntries, group_add: devices.groups };
    const login = loginMount();
    if (login) qa.volumes = [login];
    const generated = JSON.stringify({ services: { qa } }, null, 2) + '\n';
    const ids = host.docker(['ps', '-aq', '--filter', `label=devcontainer.local_folder=${host.root}`,
        '--filter', 'label=com.docker.compose.service=qa']).split('\n').filter(Boolean);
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
        if (active.State.Running && /python\S*\s+-m\s+(pytest|scripts\.(run_dut_tests|journey_report))\b/
            .test(host.docker(['top', active.Id, '-eo', 'pid,args']))) {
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
    const cli = codeCli();
    const host = linuxHost();
    const io = linuxIO(host);
    const approved = await confirmDevices(host.distro ? windowsDevices() : linuxDevices(io));
    const attached = [];
    try {
        if (host.distro) attachWindows(approved, host.distro, attached);
        setupContainer(host, deviceSettings(await resolveDevices(io, approved, host.distro), io));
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
