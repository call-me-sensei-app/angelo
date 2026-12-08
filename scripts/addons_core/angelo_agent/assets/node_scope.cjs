// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Angelo starts an npm CLI's script as `node --require <this> <script>`, and names this file in NODE_OPTIONS too, after
// the person's own options (cli_windows.launch_command). Node resolves a package name through every folder above the
// script up to the drive's root (`C:\node_modules` included, which any user may create), so a package the CLI lacks
// could be loaded from a folder another account planted it in. In a Node process whose main script lies inside the
// folders ANGELO_NODE_SCOPE lists (the package tree Angelo judged and the NODE_PATH folders it judged), a module then
// resolves only inside them: by `require` and, with `module.register` (Node 20.6+, which Angelo requires), by `import`.
// Anything else is "not found", as if it were not installed. That covers the CLI's worker threads, its forks and any
// Node it starts on a script of its own, whatever environment or `execArgv` the CLI gives them: while it acts, this
// file adds the scope and itself to every child's environment and to every worker's `execArgv` (the final-head
// review of d4bc8a7db11, NIT-1). A Node program of the person's (an MCP server the CLI starts) has its main script
// elsewhere: its resolution is left alone, with this file in its environment. Started by Angelo (this file on the
// command line) with no scope, it refuses to run (the break-it delta reviews of c3d6a15188e, SHOULD-R2-1, and
// 87585dd9197, SHOULD-R3-1 and NIT-R3-1; doc/angelo/ai_providers.rst, "npm shims never run").
"use strict";
// Bare module names, never "node:": that prefix is Node 14.18+, and every Node the CLI starts carries this file, a
// person's own program on an older Node included (final-head review of ae43d0016b2, NIT-5). Worker threads are
// Node 12+ without a flag; a Node without them has no worker to scope.
const Module = require("module");
const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const childProcess = require("child_process");
const threads = (() => {
  try { return require("worker_threads"); } catch (error) { return { isMainThread: true }; }
})();

const ONCE = Symbol.for("angelo.node_scope");
const SCOPE = "angelo.node_scope";
if (!globalThis[ONCE]) {   // Once per thread: the command line and NODE_OPTIONS both name this file.
  globalThis[ONCE] = true;
  const fold = process.platform === "win32" || process.platform === "darwin" ? (text) => text.toLowerCase() : (t) => t;
  const canonical = (place) => {
    let real = path.resolve(place);
    try { real = fs.realpathSync.native(real); } catch (error) { /* A NODE_PATH folder that does not exist yet. */ }
    return real;
  };
  const me = fold(canonical(__filename));
  const named = process.execArgv.some((arg, index, all) => {   // --require <this>, -r <this>, --require=<this>
    const flag = arg === "--require" || arg === "-r";
    const value = arg.startsWith("--require=") ? arg.slice(10) : flag ? all[index + 1] : "";
    return Boolean(value) && fold(canonical(value)) === me;
  });
  const listed = (process.env.ANGELO_NODE_SCOPE || "").split(";").filter(Boolean);
  // A worker has no main script of its own when this runs: it follows the decision of the thread that started it,
  // passed as environment data (which every worker inherits, whatever `env` it was given).
  // Environment data is Node 14.18+; an older Node (only ever a program of the person's own: Angelo refuses one older
  // than 20.6 for the CLI) has no workers that could follow a decision, and must still start (final-head review of
  // b62dfc4c7b7, NIT-2).
  const shared = typeof threads.setEnvironmentData === "function";
  const decided = threads.isMainThread || !shared ? undefined : threads.getEnvironmentData(SCOPE);
  if (!threads.isMainThread) {
    if (Array.isArray(decided)) guard(decided);
  } else if (!listed.length) {
    if (named) {
      process.stderr.write("Angelo: this CLI was started without the folders it may load packages from; "
                           + "it won't run.\n");
      process.exit(78);
    }
  } else {
    const allowed = [...listed.map(canonical), path.dirname(canonical(__filename))]   // This folder: the hooks file.
      .map((root) => fold(root.endsWith(path.sep) ? root : root + path.sep));
    const acting = Boolean(process.argv[1]) && within(allowed, canonical(process.argv[1]));
    if (shared) threads.setEnvironmentData(SCOPE, acting ? allowed : null);   // What this process's workers follow.
    if (acting) guard(allowed);
  }

  function within(allowed, file) {
    const name = fold(path.resolve(file) + path.sep);
    return allowed.some((root) => name.startsWith(root));
  }

  function guard(allowed) {
    carry(allowed);
    const inside = (file) => within(allowed, file);
    const resolve = Module._resolveFilename;
    Module._resolveFilename = function scoped(request, ...rest) {
      const found = resolve.call(this, request, ...rest);
      if (path.isAbsolute(found) && !inside(found)) {   // A built-in comes back bare ("fs"), never a path.
        const error = new Error(`Cannot find module '${request}' inside the CLI's own installation`);
        error.code = "MODULE_NOT_FOUND";
        throw error;
      }
      return found;
    };
    if (typeof Module.register === "function") {
      const hooks = pathToFileURL(path.join(__dirname, "node_scope_hooks.mjs")).href;
      Module.register(hooks, { data: { folded: allowed } });
    }
  }

  // Every process and worker started from here gets the scope and this file, so a child given its own environment
  // (none of the CLI's NODE_OPTIONS or ANGELO_NODE_SCOPE) or a worker given `execArgv: []` is scoped as an inherited
  // one is. It acts only where its main script lies inside the scope, so other programs are unchanged.
  function carry(allowed) {
    const scope = allowed.join(";");
    const named = '--require "' + __filename.replace(/\\/g, "/") + '"';
    const key = (pairs, name) => Object.keys(pairs).find((each) => each.toUpperCase() === name) || name;
    const scoped = (given) => {
      const env = Object.assign({}, given === undefined || given === null ? process.env : given);
      env[key(env, "ANGELO_NODE_SCOPE")] = scope;
      const options = key(env, "NODE_OPTIONS");
      if (!String(env[options] || "").includes(named)) env[options] = [env[options], named].filter(Boolean).join(" ");
      return env;
    };
    const spawn = childProcess.ChildProcess.prototype.spawn;   // spawn, exec, execFile and fork all start here.
    childProcess.ChildProcess.prototype.spawn = function scopedSpawn(options) {
      if (options && Array.isArray(options.envPairs)) {
        const pairs = {};
        for (const pair of options.envPairs) {
          const at = pair.indexOf("=", 1);
          pairs[at > 0 ? pair.slice(0, at) : pair] = at > 0 ? pair.slice(at + 1) : "";
        }
        options = Object.assign({}, options, { envPairs: Object.entries(scoped(pairs)).map(([k, v]) => k + "=" + v) });
      }
      return spawn.call(this, options);
    };
    // Each calls the binding directly. The options go where Node's own signature reads them (final-head review of
    // b62dfc4c7b7, NIT-1: appended after a null or undefined options argument, they were ignored): execSync(command,
    // options); spawnSync and execFileSync(file, args, options), or (file, options) when no args list is given.
    for (const name of ["spawnSync", "execFileSync", "execSync"]) {
      const original = childProcess[name];
      childProcess[name] = function scopedSync(...args) {
        const hasArgs = name !== "execSync" && (Array.isArray(args[1]) || (args[1] == null && args.length > 2));
        const slot = hasArgs ? 2 : 1;
        const given = args[slot];
        // null is filled only where Node itself accepts it (execSync, execFileSync); spawnSync refuses it, and still
        // does (final-head review of ae43d0016b2, NIT-7).
        if (given === undefined || (given === null && name !== "spawnSync")) {
          while (args.length < slot) args.push(undefined);
          args[slot] = { env: scoped() };
        } else if (given && typeof given === "object" && !Array.isArray(given)) {
          args[slot] = Object.assign({}, given, { env: scoped(given.env) });
        }   // Anything else Node itself refuses, as it would have.
        return original.apply(this, args);
      };
    }
    if (typeof threads.Worker === "function") {
      const Worker = threads.Worker;
      threads.Worker = class ScopedWorker extends Worker {
        constructor(file, options) {
          options = Object.assign({}, options);
          if (Array.isArray(options.execArgv)) options.execArgv = ["--require", __filename, ...options.execArgv];
          if (options.env && typeof options.env === "object") options.env = scoped(options.env);
          super(file, options);
        }
      };
    }
    // `import { spawn } from "node:child_process"` reads the patched functions: Node builds a built-in's ESM
    // namespace on its first import, after this runs; synced anyway in case something imported it first.
    if (typeof Module.syncBuiltinESMExports === "function") Module.syncBuiltinESMExports();
  }
}
