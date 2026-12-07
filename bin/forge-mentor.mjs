#!/usr/bin/env node
/**
 * Zero-dependency npx installer / uninstaller launcher for FORGE.
 * Delegates to the bundled cross-platform shell / PowerShell scripts.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const SELF_PATH = fs.realpathSync(fileURLToPath(import.meta.url));
const PKG_ROOT = path.resolve(path.dirname(SELF_PATH), "..");
const PKG_JSON = JSON.parse(fs.readFileSync(path.join(PKG_ROOT, "package.json"), "utf8"));

const USAGE = `forge-mentor v${PKG_JSON.version} — FORGE zero-clone installer

Usage:
  npx -y github:simoncao2000/FORGE [options]
  npx -y github:simoncao2000/FORGE uninstall [options]

Install options (default):
  --version-tag <vX.Y.Z>      Install a specific release tag (default: latest)
  --wheel <path>              Install from a local .whl file
  --method <auto|uv|pipx|venv>
                              Installer backend (default: auto)
  --no-setup                  Skip automatic agent MCP + SKILL.md wiring
  --no-init                   Skip forge init after installation
  --with-runners              Also build Docker runner images + pull postgres:16

Uninstall options:
  --purge-data                Also delete forge.db and config.yaml in FORGE_HOME
  --remove-runners            Also remove built FORGE Docker runner images

General options:
  --uninstall                 Same as the 'uninstall' subcommand
  -v, --version               Print package version
  -h, --help                  Show this help
`;

function fail(message) {
  console.error(`[forge-mentor] ${message}`);
  process.exit(2);
}

function parseArgs(argv) {
  const opts = {
    action: null,
    versionTag: null,
    wheel: null,
    method: null,
    noSetup: false,
    noInit: false,
    withRunners: false,
    purgeData: false,
    removeRunners: false,
    help: false,
    version: false,
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "-h" || arg === "--help") {
      opts.help = true;
      continue;
    }
    if (arg === "-v" || arg === "--version") {
      opts.version = true;
      continue;
    }
    if (arg === "--uninstall") {
      if (opts.action && opts.action !== "uninstall") {
        fail(`Conflicting command '${opts.action}' with '--uninstall'.`);
      }
      opts.action = "uninstall";
      continue;
    }
    if (arg === "install" || arg === "uninstall") {
      if (opts.action && opts.action !== arg) {
        fail(`Conflicting commands '${opts.action}' and '${arg}'.`);
      }
      opts.action = arg;
      continue;
    }

    const readValue = (flag) => {
      if (arg.startsWith(`${flag}=`)) {
        const val = arg.slice(flag.length + 1);
        if (!val) fail(`Missing value for ${flag}.`);
        return val;
      }
      const next = argv[i + 1];
      if (!next || next.startsWith("-")) fail(`Missing value for ${flag}.`);
      i += 1;
      return next;
    };

    if (arg === "--version-tag" || arg.startsWith("--version-tag=")) {
      opts.versionTag = readValue("--version-tag");
    } else if (arg === "--wheel" || arg.startsWith("--wheel=")) {
      opts.wheel = path.resolve(readValue("--wheel"));
    } else if (arg === "--method" || arg.startsWith("--method=")) {
      const m = readValue("--method");
      if (!["auto", "uv", "pipx", "venv"].includes(m)) {
        fail(`Unsupported --method '${m}' (expected auto, uv, pipx, or venv).`);
      }
      opts.method = m;
    } else if (arg === "--no-setup") {
      opts.noSetup = true;
    } else if (arg === "--no-init") {
      opts.noInit = true;
    } else if (arg === "--with-runners") {
      opts.withRunners = true;
    } else if (arg === "--purge-data") {
      opts.purgeData = true;
    } else if (arg === "--remove-runners") {
      opts.removeRunners = true;
    } else {
      fail(`Unknown argument '${arg}'. Run with --help for usage.`);
    }
  }

  opts.action = opts.action || "install";

  if (opts.action === "install" && (opts.purgeData || opts.removeRunners)) {
    fail("--purge-data and --remove-runners are only valid with 'uninstall'.");
  }
  if (
    opts.action === "uninstall" &&
    (opts.versionTag || opts.wheel || opts.method || opts.noSetup || opts.noInit || opts.withRunners)
  ) {
    fail("Install flags cannot be combined with 'uninstall'.");
  }

  return opts;
}

function runScript(action, opts) {
  const env = { ...process.env };
  const isWin = process.platform === "win32";
  const scriptName =
    action === "uninstall" ? (isWin ? "uninstall.ps1" : "uninstall.sh") : isWin ? "install.ps1" : "install.sh";
  const scriptPath = path.join(PKG_ROOT, "scripts", scriptName);

  if (!fs.existsSync(scriptPath)) {
    console.error(`[forge-mentor] Missing bundled script: ${scriptPath}`);
    process.exit(1);
  }

  if (action === "install") {
    if (opts.versionTag) env.FORGE_VERSION = opts.versionTag;
    if (opts.wheel) env.FORGE_WHEEL_PATH = opts.wheel;
    if (opts.method) env.FORGE_INSTALL_METHOD = opts.method;
    if (opts.noSetup) env.FORGE_NO_SETUP = "1";
    if (opts.noInit) env.FORGE_NO_INIT = "1";
    if (opts.withRunners) env.FORGE_WITH_RUNNERS = "1";
  } else {
    if (opts.purgeData) env.FORGE_PURGE_DATA = "1";
    if (opts.removeRunners) env.FORGE_REMOVE_RUNNERS = "1";
  }

  if (!isWin) {
    const posixArgs = [scriptPath];
    if (action === "uninstall") {
      if (opts.purgeData) posixArgs.push("--purge-data");
      if (opts.removeRunners) posixArgs.push("--remove-runners");
    }
    const res = spawnSync("sh", posixArgs, { stdio: "inherit", env });
    if (res.error) {
      console.error(`[forge-mentor] Failed to execute sh: ${res.error.message}`);
      process.exit(1);
    }
    process.exit(res.status ?? 1);
  }

  const psArgs = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", scriptPath];
  if (action === "uninstall") {
    if (opts.purgeData) psArgs.push("-PurgeData");
    if (opts.removeRunners) psArgs.push("-RemoveRunners");
  }

  let res = spawnSync("pwsh", psArgs, { stdio: "inherit", env });
  if (res.error && res.error.code === "ENOENT") {
    res = spawnSync("powershell.exe", psArgs, { stdio: "inherit", env });
  }
  if (res.error) {
    console.error(`[forge-mentor] Failed to execute PowerShell: ${res.error.message}`);
    process.exit(1);
  }
  process.exit(res.status ?? 1);
}

const opts = parseArgs(process.argv.slice(2));
if (opts.version) {
  console.log(`forge-mentor ${PKG_JSON.version}`);
  process.exit(0);
}
if (opts.help) {
  process.stdout.write(USAGE);
  process.exit(0);
}
runScript(opts.action, opts);
