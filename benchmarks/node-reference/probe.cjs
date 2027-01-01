"use strict";

// Optional comparator for the single fixed-window accepted path only.
// Deliberately not a production transport or a claim of policy parity.
const Redis = require("ioredis");
const { RateLimiterRedis } = require("rate-limiter-flexible");
const LIMIT = 1_000_000_000;
const WINDOW_MS = 86_400_000;

function integer(text, lower, upper) {
    if (!/^\d+$/.test(text || "")) throw new Error("Expected integer argument");
    const value = Number(text);
    if (!Number.isSafeInteger(value) || value < lower || value > upper) {
        throw new Error("Fixture argument outside bound");
    }
    return value;
}

async function main() {
    const args = process.argv.slice(2);
    if (args.length !== 10) throw new Error("Invalid fixture invocation");
    const [url, prefix, mode] = args;
    const address = /^redis:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})\/0$/.exec(url);
    if (!address || Number(address[1]) > 65535 || !["bench", "cold"].includes(prefix) ||
        mode !== "accepted" || args[4] !== "1") {
        throw new Error("Only owned loopback single-budget accepted fixtures are supported");
    }
    const identities = integer(args[3], 1, 100_000);
    const offset = integer(args[5], 0, identities - 1);
    const seconds = integer(args[6], 1, 3600);
    const maxAttempts = integer(args[7], 1, LIMIT - 1);
    const sampleEvery = integer(args[8], 1, LIMIT);
    const pid = integer(args[9], 1, Number.MAX_SAFE_INTEGER);
    if (Math.floor((maxAttempts - 1) / sampleEvery) + 1 > 32768) {
        throw new Error("Too many latency samples");
    }
    if (require("ioredis/package.json").version !== "6.2.0" ||
        require("rate-limiter-flexible/package.json").version !== "11.10.0") {
        throw new Error("Comparator package versions are not pinned fixture versions");
    }

    const client = new Redis(url, {
        lazyConnect: true, connectTimeout: 2000, commandTimeout: 5000,
        enableOfflineQueue: false, maxRetriesPerRequest: 0,
        autoResendUnfulfilledCommands: false, retryStrategy: () => null,
        reconnectOnError: () => false, enableAutoPipelining: false
    });
    try {
        await client.connect();
        const info = await client.info("server");
        if (!info.split(/\r?\n/).includes(`process_id:${pid}`)) {
            throw new Error("Unexpected datastore process");
        }
        // Preserve exactly the same fixture key bytes and logical quota:
        // RateLimiterRedis appends ":" plus the identity to this prefix.
        const scope = `${prefix}-0`;
        const limiter = new RateLimiterRedis({
            storeClient: client, keyPrefix: `blood-rl:v1:${scope.length}:${scope}:${LIMIT}:${WINDOW_MS}`,
            points: LIMIT, duration: WINDOW_MS / 1000, rejectIfRedisNotReady: true,
            blockDuration: 0, inMemoryBlockOnConsumed: 0,
        });
        const samples = [];
        let attempts = 0;
        const started = process.hrtime.bigint();
        const duration = BigInt(seconds) * 1_000_000_000n;
        while (attempts < maxAttempts && process.hrtime.bigint() - started < duration) {
            const identity = `id-${(offset + attempts) % identities}`;
            const t0 = process.hrtime.bigint();
            await limiter.consume(identity, 1);
            if (attempts % sampleEvery === 0) samples.push(Number(process.hrtime.bigint() - t0));
            attempts += 1;
        }
        const report = { attempts, allowed: attempts, elapsed_ns: Number(process.hrtime.bigint() - started),
            samples_ns: samples };
        process.stdout.write(JSON.stringify(report));
    } finally {
        client.disconnect();
    }
}

main().catch(error => {
    // Fixture only. Never treat operation failure as quota admission.
    process.stderr.write(`Reference fixture failed: ${error instanceof Error ? error.message : "unexpected denial"}\n`);
    process.exitCode = 1;
});
