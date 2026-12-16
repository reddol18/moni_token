'use strict';
// moni_token launcher extension (issue #28, ADR-0017).
//
// In a window opened by the moni_token launcher - its workspace file is ~/.moni_token/workspaces/launch-*.code-workspace
// - start one `claude` terminal per entry of the workspace file's "moniToken.launch" setting, and later only the entries
// the launcher adds. Anywhere else it does nothing. Every entry is checked again here: the name is a folder name the
// launcher accepts, cwd is a folder of this window with that name, args are exactly [-c] -n <name>.
// No network, no telemetry, no file writes, no command other than claude (on Windows inside Windows PowerShell, #30).
const fs = require('fs');
const os = require('os');
const path = require('path');
const vscode = require('vscode');

const KEY = 'moniToken.launch';
const MAX_TERMINALS = 20;
// Look again after a folder change the configuration has not caught up with (see sync below).
const RETRY_MS = [250, 1000, 3000, 8000];
// Start the terminals one after another, this far apart, not all in one tick. Measured 2026-12-16/17 (6-core PC): with
// 8 (and 5) claude sessions started together the CPU was saturated and the stdio MCP server "mnemento" (~1.4 s alone)
// missed Claude Code's 30 s connect timeout in 7 of 8 (3 of 5) sessions, while 6-10 mnemento servers started alone at
// once did not. So the burst of claude startups is the cause; 5 s is several times a lone server's start and lets each
// claude get through its own startup before the next begins, at a cost of 35 s for 8 terminals.
const STAGGER_MS = 5000;
const WIN = process.platform === 'win32';
// launcher.NAME_RX / name_ok: Python's \w is Unicode letters, numbers and _.
const NAME_RX = /^\.?[\p{L}\p{N}_][\p{L}\p{N}_.\- ]{0,99}$/u;
const WS_FILE_RX = /^launch-[A-Za-z0-9_-]{1,53}\.code-workspace$/;

const norm = (p) => {
  const s = String(p).replace(/\\/g, '/').replace(/\/+$/, '');
  return WIN ? s.toLowerCase() : s;
};

function nameOk(name) {
  return typeof name === 'string' && NAME_RX.test(name) && !/[. ]$/.test(name) && name !== '.' && name !== '..';
}

// The data folder moni_token writes to (config.data_dir): MONI_TOKEN_HOME, else ~/.moni_token.
function workspacesDir(env) {
  return path.join(env.MONI_TOKEN_HOME || path.join(os.homedir(), '.moni_token'), 'workspaces');
}

// True only for a launcher workspace file: a real file directly in the workspaces folder, named launch-*.code-workspace.
function isLauncherWorkspace(uri, env) {
  if (!uri || uri.scheme !== 'file') return false;
  const file = uri.fsPath;
  if (!WS_FILE_RX.test(path.basename(file))) return false;
  if (norm(path.dirname(path.resolve(file))) !== norm(path.resolve(workspacesDir(env)))) return false;
  try {
    return fs.lstatSync(file).isFile();
  } catch (e) {
    return false;
  }
}

// The "moniToken.launch" value of the workspace file itself. Real run (2026-12-14 16:47): after the launcher rewrote the
// file, VS Code updated the folder list but the configuration kept the old value for good (no event, 4 retries over 12 s).
// So read the file (moni_token writes it with json.dumps; isLauncherWorkspace already checked where it is) and use the
// configuration's workspace value only when the file cannot be read or is not plain JSON (a hand edit with comments).
const MAX_WS_BYTES = 1 << 20;
function readBlock(file, fallback) {
  try {
    if (fs.statSync(file).size > MAX_WS_BYTES) return { src: 'config', block: fallback() };
    const doc = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^﻿/, ''));
    const settings = doc && typeof doc === 'object' ? doc.settings : undefined;
    const block = settings && typeof settings === 'object' && !Array.isArray(settings) ? settings[KEY] : undefined;
    return { src: 'file', block };
  } catch (e) {
    return { src: 'config', block: fallback() };
  }
}

function argsOk(args, name) {
  if (!Array.isArray(args)) return false;
  const want = args.length === 3 ? ['-c', '-n', name] : ['-n', name];
  return args.length === want.length && args.every((a, i) => a === want[i]);
}

// The entries to start, checked against this window's folders: {ok: [...], pending: [...], missing: [...], bad: n}.
// pending = well-formed, but cwd is not (yet) a folder of this window; missing = folders of this window no entry names.
// The folder list and the settings can change in either order when the launcher rewrites the file.
function validate(block, folders) {
  const out = { ok: [], pending: [], missing: [], bad: 0 };
  const named = new Set();
  const finish = () => {
    out.missing = folders.filter((f) => !named.has(norm(f)));
    return out;
  };
  if (block === undefined || block === null) return finish();
  if (typeof block !== 'object' || block.version !== 1 || !Array.isArray(block.terminals)) {
    out.bad = 1;
    return finish();
  }
  block.terminals.forEach((t) => { if (t && typeof t.cwd === 'string') named.add(norm(t.cwd)); });
  const seen = new Set();
  block.terminals.slice(0, MAX_TERMINALS).forEach((t) => {
    const keys = t && typeof t === 'object' ? Object.keys(t) : [];
    if (!keys.length || keys.some((k) => !['name', 'cwd', 'args'].includes(k)) || !nameOk(t.name)
        || typeof t.cwd !== 'string' || !argsOk(t.args, t.name) || seen.has(norm(t.name))) {
      out.bad += 1;
      return;
    }
    seen.add(norm(t.name));
    const folder = folders.find((f) => norm(f) === norm(t.cwd));
    if (!folder) {
      out.pending.push(t);
    } else if (norm(path.basename(folder)) !== norm(t.name)) {
      out.bad += 1;
    } else {
      out.ok.push({ name: t.name, cwd: folder, args: t.args.slice() });
    }
  });
  out.bad += Math.max(0, block.terminals.length - MAX_TERMINALS);
  return finish();
}

// claude from PATH, absolute directories only. {kind: 'exe', path} runs it directly (no shell); on Windows an npm
// install (claude.cmd / claude.ps1) is {kind: 'shell'}: started through PowerShell like the fallback profile.
function resolveClaude(env, isFile) {
  const dirs = String(env.PATH || env.Path || '').split(path.delimiter).filter((d) => d && path.isAbsolute(d));
  const names = WIN ? ['claude.exe'] : ['claude'];
  for (const d of dirs) {
    for (const n of names) {
      const p = path.join(d, n);
      if (isFile(p)) return { kind: 'exe', path: p };
    }
  }
  if (WIN && dirs.some((d) => ['claude.cmd', 'claude.ps1'].some((n) => isFile(path.join(d, n))))) {
    return { kind: 'shell' };
  }
  return null;
}

// A PowerShell single-quoted string: nothing inside is expanded; a ' is written twice.
const psq = (s) => `'${String(s).replace(/'/g, "''")}'`;

// The -Command text for one entry (issue #30): back to the project folder (the profile may have moved), claude, then a
// restart hint. claude.exe is called by its full path so a `claude` alias or function from the profile changes nothing.
function psCommand(entry, claude) {
  const flags = entry.args.slice(0, -1).join(' ');   // '-c -n' or '-n' (validate() allows nothing else)
  const exe = claude.kind === 'exe' ? `& ${psq(claude.path)}` : 'claude';
  return `Set-Location -LiteralPath ${psq(entry.cwd)}; ${exe} ${flags} ${psq(entry.name)}; Write-Host ''; `
    + `Write-Host ${psq(`moni_token: claude ended. Restart: claude -c -n ${psq(entry.name)}`)}`;
}

// createTerminal options for one entry. name and args passed validate(); the name has no quote character.
// Windows (issue #30): always through Windows PowerShell with -NoExit and without -NoProfile, so the user's profile runs
// first and /quit leaves the terminal open in the project folder. Elsewhere claude is the terminal's process (untested).
function terminalOptions(entry, claude, env, win = WIN) {
  // Panel, not Editor: real runs (2026-12-14) kept only the last of N terminals opened in the editor area.
  const base = { name: entry.name, cwd: entry.cwd, location: vscode.TerminalLocation.Panel, isTransient: true };
  if (!win && claude.kind === 'exe') return { ...base, shellPath: claude.path, shellArgs: entry.args };
  const ps = path.join(env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  return { ...base, shellPath: ps, shellArgs: ['-NoLogo', '-NoExit', '-Command', psCommand(entry, claude)] };
}

const isFileSync = (p) => {
  try {
    return fs.statSync(p).isFile();
  } catch (e) {
    return false;
  }
};

function activate(context) {
  const env = process.env;
  if (!isLauncherWorkspace(vscode.workspace.workspaceFile, env)) return;
  const wsFile = vscode.workspace.workspaceFile.fsPath;
  const started = new Set();   // names this window already started (or found running); never started twice
  const mine = new Set();      // terminals this extension created
  let warned = false;
  // Local diagnostics only (View > Output > "moni_token launcher"): names, counts and exit codes, nothing stored.
  const log = vscode.window.createOutputChannel('moni_token launcher');
  const say = (m) => log.appendLine(`${new Date().toISOString()} ${m}`);
  context.subscriptions.push(log, vscode.window.onDidCloseTerminal((t) => {
    if (!mine.has(t)) return;
    mine.delete(t);
    const code = t.exitStatus ? t.exitStatus.code : undefined;
    say(`closed ${t.name} exit=${code}`);
    if (code) vscode.window.showWarningMessage(`moni_token: the ${t.name} terminal exited (code ${code}).`);
  }));

  // Real run (2026-12-14): when the launcher added a project, the folder event came while the configuration still held
  // the old value, and no configuration event followed. So while a folder of this window has no entry (or an entry
  // waits for its folder), look again a few times. Any new event starts the count over.
  let timer = null;
  let tries = 0;
  const later = () => {
    if (timer || tries >= RETRY_MS.length) return;
    const ms = RETRY_MS[tries++];
    timer = setTimeout(() => { timer = null; sync('retry'); }, ms);
  };
  const onEvent = (why) => {
    if (timer) clearTimeout(timer);
    timer = null;
    tries = 0;
    sync(why);
  };
  context.subscriptions.push({ dispose() { if (timer) clearTimeout(timer); timer = null; } });

  // Terminals waiting for their turn (STAGGER_MS). One chain for the whole window: an entry a later sync() finds (a
  // project added to the open window) joins this queue, so there is never a second chain starting terminals in parallel.
  const queue = [];
  let qTimer = null;
  const startNext = () => {
    qTimer = null;
    while (queue.length) {
      const { entry: e, claude } = queue.shift();
      // Checked at its turn, not when queued: the user may have opened a terminal of that name while it waited.
      if (vscode.window.terminals.some((t) => norm(t.name) === norm(e.name))) {
        say(`skip ${e.name}: a terminal with that name is open`);
        continue;   // nothing started, so no reason to wait before the next
      }
      const t = vscode.window.createTerminal(terminalOptions(e, claude, env));
      mine.add(t);
      say(`created ${e.name} args=${e.args.slice(0, -1).join(' ')} queued=${queue.length}`);
      // Panel terminals are created hidden; open the panel so the tabs are visible (keep focus where it is).
      if (t && typeof t.show === 'function') t.show(true);
      // The gap follows every start, also the last one, so an entry added right after still waits its turn.
      qTimer = setTimeout(startNext, STAGGER_MS);
      return;
    }
  };
  context.subscriptions.push({ dispose() { if (qTimer) clearTimeout(qTimer); qTimer = null; queue.length = 0; } });

  const sync = (why) => {
    // Only the workspace file's own value: not user settings, not a project's .vscode/settings.json.
    const { src, block } = readBlock(wsFile,
      () => (vscode.workspace.getConfiguration().inspect(KEY) || {}).workspaceValue);
    const folders = (vscode.workspace.workspaceFolders || []).filter((f) => f.uri.scheme === 'file')
      .map((f) => f.uri.fsPath);
    const v = validate(block, folders);
    say(`sync(${why}) src=${src} folders=${folders.length} ok=${v.ok.map((e) => e.name).join(',')} pending=${v.pending.length}`
      + ` bad=${v.bad} missing=${v.missing.length}`);
    if (v.pending.length || v.missing.length) later();
    if (v.bad && !warned) {
      warned = true;
      vscode.window.showWarningMessage(`moni_token: ${v.bad} terminal entr${v.bad === 1 ? 'y' : 'ies'} refused.`);
    }
    const todo = v.ok.filter((e) => !started.has(norm(e.name)));
    if (!todo.length) return;
    const claude = resolveClaude(env, isFileSync);
    if (!claude) {
      vscode.window.showErrorMessage('moni_token: claude was not found on PATH; no terminal started.');
      return;
    }
    // Marked started when queued, so a sync() while the queue drains does not queue the same entry again.
    for (const e of todo) {
      started.add(norm(e.name));
      queue.push({ entry: e, claude });
    }
    say(`queued ${todo.map((e) => e.name).join(',')} waiting=${queue.length}`);
    if (!qTimer) startNext();   // the first one now; otherwise the running chain reaches them
  };

  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration((ev) => { if (ev.affectsConfiguration(KEY)) onEvent('config'); }),
    vscode.workspace.onDidChangeWorkspaceFolders(() => onEvent('folders')),
  );
  onEvent('start');
}

function deactivate() {}

module.exports = { activate, deactivate, nameOk, isLauncherWorkspace, readBlock, validate, resolveClaude,
  terminalOptions, psCommand, STAGGER_MS };
