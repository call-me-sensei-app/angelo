// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
//
// The `import` half of node_scope.cjs (registered by it): a file module resolves only inside the folders Angelo
// judged; anything else is ERR_MODULE_NOT_FOUND, as if it were not installed.
import path from "node:path";
import { fileURLToPath } from "node:url";

let folded = [];
const fold = process.platform === "win32" || process.platform === "darwin" ? (text) => text.toLowerCase() : (text) => text;

export async function initialize(data) {
  folded = (data && data.folded) || [];
}

export async function resolve(specifier, context, next) {
  const result = await next(specifier, context);
  if (folded.length && result.url.startsWith("file:")) {
    const name = fold(path.resolve(fileURLToPath(result.url)) + path.sep);
    if (!folded.some((root) => name.startsWith(root))) {
      const error = new Error(`Cannot find package '${specifier}' inside the CLI's own installation`);
      error.code = "ERR_MODULE_NOT_FOUND";
      throw error;
    }
  }
  return result;
}
