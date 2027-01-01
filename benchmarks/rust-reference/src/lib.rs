//! Owned loopback benchmark probes, not production limiters.
use redis::{Client, Script};
use redis_rate::{Limit, Limiter};
use std::{
    error::Error,
    time::{Duration, Instant},
};

#[derive(Clone, Copy)]
pub enum Mode {
    Library,
    Persistent,
}

const RATE: usize = 1;
const BURST: usize = 50_000;
const IDENTITIES: usize = 100;
const PREFIX: &str = "rate:";

// Fixture-only GCRA implementation using Redis server time, one persistent
// synchronous connection per worker and redis-rs's normal Script API.
// Same theoretical-arrival state and ceil-second expiry as redis-rate 0.1.1.
// This is an independent reference, not an additional production library.
const GCRA: &str = r#"
local t = redis.call('TIME')
local now = tonumber(t[1]) - 1483228800 + tonumber(t[2]) / 1000000
local old = tonumber(redis.call('GET', KEYS[1])) or now
local burst = tonumber(ARGV[1])
local cost = tonumber(ARGV[2])
local tat = math.max(now, old) + cost
local reset = tat - now
if reset > burst then
    return {0, 0, 0}
end
redis.call('SET', KEYS[1], tat, 'EX', math.ceil(reset))
return {1, math.floor(burst - reset), math.floor(reset * 1000)}
"#;

type Result<T> = std::result::Result<T, Box<dyn Error>>;

fn integer(text: &str, lower: usize, upper: usize) -> Result<usize> {
    let n: usize = text.parse()?;
    if n < lower || n > upper || n.to_string() != text {
        return Err("fixture integer outside bound".into());
    }
    Ok(n)
}

fn run(mode: Mode) -> Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() != 10 {
        return Err("invalid fixture invocation".into());
    }
    let port = integer(
        args[0].strip_prefix("redis://127.0.0.1:").and_then(|s| s.strip_suffix("/0"))
            .ok_or("only local loopback fixture supported")?,
        1, 65535,
    )?;
    if args[1] != "bench" || args[3] != "100" || args[4] != "1" {
        return Err("only 100-identity single-budget GCRA fixture supported".into());
    }
    let offset = integer(&args[5], 0, 99)?;
    let seconds = integer(&args[6], 1, 30)?;
    let max_attempts = integer(&args[7], 1, 4_900_000)?;
    let stride = integer(&args[8], 1, 4_900_000)?;
    if (max_attempts - 1) / stride + 1 > 32_768 {
        return Err("invalid sample stride".into());
    }
    let pid = integer(&args[9], 1, 2_147_483_647)?;
    let weight = match args[2].as_str() {
        "accepted" => 1,
        "seed" if offset == 0 && max_attempts == IDENTITIES => 1000,
        _ => return Err("invalid fixture workload".into()),
    };
    let client = Client::open(format!("redis://127.0.0.1:{port}/0"))?;
    let mut connection = client.get_connection_with_timeout(Duration::from_secs(2))?;
    connection.set_read_timeout(Some(Duration::from_secs(5)))?;
    connection.set_write_timeout(Some(Duration::from_secs(5)))?;
    let info: String = redis::cmd("INFO").arg("server").query(&mut connection)?;
    let expected_pid = format!("process_id:{pid}");
    if !info.lines().any(|line| line.trim() == expected_pid) {
        return Err("unexpected datastore process".into());
    }
    // Library obtains a new connection per allow_n; the retained guard
    // connection is dropped before measurement. Persistent mode keeps it.
    let (mut connection, limiter) = match mode {
        Mode::Library => {
            drop(connection);
            (None, Some(Limiter::new(client).set_key_prefix(PREFIX)))
        }
        Mode::Persistent => (Some(connection), None),
    };
    let limit = Limit::new(RATE, BURST, 1);
    let script = Script::new(GCRA);
    let mut attempts = 0usize;
    let mut samples = Vec::with_capacity((max_attempts - 1) / stride + 1);
    let duration = Duration::from_secs(seconds as u64);
    let start = Instant::now();
    while attempts < max_attempts && start.elapsed() < duration {
        let identity = format!("bench:id-{}", (offset + attempts) % IDENTITIES);
        let t0 = Instant::now();
        match (&mut connection, &limiter) {
            (None, Some(limiter)) => {
                let result = limiter.allow_n(&identity, &limit, weight)?;
                let reset = result.reset_after.as_secs();
                if result.limited || result.retry_after.is_some()
                    || result.remaining > BURST || reset == 0 || reset > BURST as u64
                    || (result.remaining as u64 + reset).abs_diff(BURST as u64) > 2
                    || (weight == 1000 && (result.remaining != BURST - weight || reset != 1000))
                {
                    return Err("unexpected library admission reply".into());
                }
            }
            (Some(connection), None) => {
                let (allowed, remaining, reset_ms): (u8, usize, u64) = script
                    .key(format!("{PREFIX}{identity}")).arg(BURST).arg(weight).invoke(connection)?;
                if allowed != 1 || remaining > BURST || reset_ms == 0
                    || reset_ms > (BURST as u64) * 1000
                    || (remaining as u64 + reset_ms.div_ceil(1000)).abs_diff(BURST as u64) > 1
                    || (weight == 1000 && (remaining != BURST - weight || reset_ms != 1_000_000))
                {
                    return Err("unexpected persistent reference admission reply".into());
                }
            }
            _ => return Err("invalid fixture mode".into()),
        }
        if attempts % stride == 0 {
            samples.push(t0.elapsed().as_nanos());
        }
        attempts += 1;
    }
    // All values are bounded integers; Debug array is valid JSON.
    println!(
        "{{\"attempts\":{attempts},\"allowed\":{attempts},\"elapsed_ns\":{},\"samples_ns\":{samples:?}}}",
        start.elapsed().as_nanos(),
    );
    Ok(())
}

pub fn main(mode: Mode) {
    if let Err(error) = run(mode) {
        eprintln!("Rust GCRA fixture failed: {error}");
        std::process::exit(1);
    }
}
