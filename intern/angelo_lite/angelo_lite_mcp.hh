/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace angelo::lite {

/* Runs an in-process JSON-RPC 2.0 MCP server on stdin/stdout until EOF. */
int run_mcp_stdio();

}  // namespace angelo::lite
