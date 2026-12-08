/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 *
 * `vsnprintf` that also reads numbered directives (`%2$d`) the same way on every platform.
 *
 * A translation may need its printf arguments in another order than the English call passes them:
 * Arabic is stored in visual order, where a sentence's directives stand last-first, so its build
 * numbers them (`locale/angelo/po/ar.po`). POSIX `vsnprintf` reads numbered directives but the
 * Microsoft C runtime does not, so Blender's printing functions format through this one.
 */

#include <cstdarg>
#include <cstddef>

/**
 * `vsnprintf(dst, dst_maxncpy, format, args)`: a format with no numbered directive goes to the C
 * library unchanged.
 * A numbered format is read here: every directive numbered (`%1$` to `%32$`), each argument read
 * once as one type, numbers 1 to N without a gap. Only the subset translations use: flags `-+ #0`, a
 * width, a precision and `d i` (int), `s` (const char *), `f F e E g G` (double), and `%%`.
 * At most 64 directives, including `%%`; no length modifier, `*`, `%u`, `%c`, `%p` or `%n`.
 * A format outside these rules is written out as it stands,
 * never read (no argument is touched); `scripts/angelo/i18n/positional.py` refuses the same set.
 * Returns the length of the whole result (as `vsnprintf`), or -1 when a directive fails to format,
 * with `dst` then holding the format unread (callers with fixed buffers read it unchecked).
 */
int BLI_vsnprintf_positional(char *dst, size_t dst_maxncpy, const char *format, va_list args);
