// Refuse network use in the Node driver: loaded with `node --import` before the driver, so it
// is in place before any tool module runs. A name lookup, reverse lookup, connection or datagram
// to anything other than loopback or a Unix socket ends the process with exit code 3 and a
// message on stderr. A host is local only if it is `localhost` or an IP address literal that is
// loopback or unspecified; any other name is refused before it reaches the resolver.

import dgram from "node:dgram";
import dns from "node:dns";
import net from "node:net";

const EXIT_CODE = 3;
const local = new net.BlockList();
local.addSubnet("127.0.0.0", 8, "ipv4");
local.addAddress("0.0.0.0", "ipv4");
local.addAddress("::1", "ipv6");
local.addAddress("::", "ipv6");

function isLocal(host) {
	// Node fills in localhost when no host is given.
	if (host === undefined || host === null) return true;
	if (typeof host !== "string") return false;
	if (host === "localhost") return true;
	const family = net.isIP(host);
	return family !== 0 && local.check(host, family === 4 ? "ipv4" : "ipv6");
}

function refuse(what) {
	process.stderr.write(`editfidelity: network use refused: ${what}\n`);
	process.exit(EXIT_CODE);
}

// Node's own rule (net.js `isPipeName`): a string that is not a non-negative number is a path.
const isPipeName = (value) => typeof value === "string" && !(Number(value) >= 0);

const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
	// connect(options[, cb]), connect(path[, cb]), connect(port[, host][, cb]), or the
	// [options, cb] array net.connect passes after normalising its own arguments.
	const first = Array.isArray(args[0]) ? args[0][0] : args[0];
	if (typeof first === "object" && first !== null) {
		if (first.path === undefined && !isLocal(first.host)) refuse(`connect to ${first.host}`);
	} else if (!isPipeName(first)) {
		const host = typeof args[1] === "string" ? args[1] : undefined;
		if (!isLocal(host)) refuse(`connect to ${host}`);
	}
	return connect.apply(this, args);
};

// Every resolver entry point, on the module, on dns.promises, and on both Resolver classes.
// The first argument is the name or, for reverse and lookupService, the address.
const isLookup = (name) =>
	/^resolve/.test(name) || ["lookup", "lookupService", "reverse"].includes(name);

function guardLookups(target, owner = target) {
	for (const name of Object.getOwnPropertyNames(owner)) {
		const original = owner[name];
		if (!isLookup(name) || typeof original !== "function") continue;
		const reverse = name === "reverse" || name === "lookupService";
		const what = reverse ? "reverse lookup of" : "lookup of";
		target[name] = function (host, ...rest) {
			if (!isLocal(host)) refuse(`${what} ${host}`);
			return original.call(this, host, ...rest);
		};
	}
}

function guardPrototype(prototype) {
	// Resolver methods live on an internal base class; shadow each on the public prototype.
	let owner = prototype;
	while (owner && owner !== Object.prototype) {
		guardLookups(prototype, owner);
		owner = Object.getPrototypeOf(owner);
	}
}

guardLookups(dns);
guardLookups(dns.promises);
guardPrototype(dns.Resolver.prototype);
guardPrototype(dns.promises.Resolver.prototype);

// UDP: send(msg[, offset, length][, port][, address][, cb]) and connect(port[, address][, cb]).
// Any string after the message is the address; without one Node uses localhost or the
// connected peer, which connect has already checked.
for (const name of ["send", "connect"]) {
	const original = dgram.Socket.prototype[name];
	const from = name === "send" ? 1 : 0;
	dgram.Socket.prototype[name] = function (...args) {
		for (const arg of args.slice(from)) {
			if (typeof arg === "string" && !isLocal(arg)) refuse(`datagram to ${arg}`);
		}
		return original.apply(this, args);
	};
}
