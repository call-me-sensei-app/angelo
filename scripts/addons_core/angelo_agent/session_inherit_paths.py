# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Strictly O(N), zero-backtracking, zero-allowlist filesystem path & URI scrubbers for ``session_inherit``.

Cleanly redacts quoted/backticked paths (LF, CRLF, CR-only, single-line JSON, Unicode, root-level quoted
files, whitespace roots, escaped/curly apostrophes) and unambiguously bounded unquoted paths as
``[path omitted]``. Unpunctuated ambiguous clauses fail closed to clause end as
``[path omitted; ambiguous text omitted]``. No ``bpy`` at import.
"""

import re

OMITTED = "[path omitted]"
AMBIGUOUS_OMITTED = "[path omitted; ambiguous text omitted]"

_QUOTED_PREFIX = re.compile(
    r"[^\S\r\n]*(?:(?:file|ssh|sftp|smb)://|\\\\|//[^\s/<>|\r\n]+/|[A-Za-z]:[/\\]|~[^\s/<>|\r\n\\]*[/\\]|/[^/<>|\r\n]+/)",
    re.IGNORECASE,
)
_QUOTED_ROOT_FILE = re.compile(r"[^\S\r\n]*/[^/<>|\r\n]+")
_QUOTED_QUICK = re.compile(r"[^\S\r\n]*(?:(?:file|ssh|sftp|smb)://|[/\\~]|[A-Za-z]:[/\\])", re.IGNORECASE)
_OPEN_QUOTE = re.compile(r'["\'`]')
_STOP_STR = "\r\n\"`<>|”」』】）》〉，。！？；：、"
_UNQUOTED_START = re.compile(
    r"(?:\b(?:file|ssh|sftp|smb)://"
    r"|\\\\"
    r"|(?<![A-Za-z0-9_.:/-])//[^\s/\"'`<>|\\]+/"
    r"|(?<![A-Za-z0-9_])[A-Za-z]:[/\\]"
    r"|(?<![A-Za-z0-9_])~[^\s/\"'`<>|\\~]*[/\\]"
    r"|(?<![A-Za-z0-9_./-])/(?=[^\s/\"'`<>|\\]))[^\s\"`<>|”」』】）》〉，。！？；：、]*",
    re.IGNORECASE,
)
_NEW_PATH_TOKEN = re.compile(
    r"^(?:(?:https?|file|ssh|sftp|smb)://|\\\\|[A-Za-z]:[/\\]|~[^\s/\"'`<>|\\~]*[/\\]|/)",
    re.IGNORECASE,
)
_URL_TOKEN = re.compile(r"^https?://", re.IGNORECASE)
_VERSION_STEM = re.compile(
    r"^(?:v|r|rev)?\d+(?:\.\d+)+(?:[A-Za-z][A-Za-z0-9]*)?[,.;:!?)'\"”」』】）》〉]*$",
    re.IGNORECASE,
)
_DOT_VER_EXT = re.compile(r"^(?:v|r|rev)\d+(?:[A-Za-z][A-Za-z0-9]*)?$", re.IGNORECASE)
_DOT_VER_NUM = re.compile(r"^\d+(?:[A-Za-z][A-Za-z0-9]*)?$")
_TOK_RE = re.compile(r"[^\S\r\n]*([^\s\"`<>|”」』】）》〉，。！？；：、]+)")
_TOK_CONT = re.compile(r"[^\s\"`<>|”」』】）》〉，。！？；：、]+")
_CLAUSE_TOK = re.compile(r"[^\s\r\n]+")
_OPEN_BRACKET = {"(": 0, "[": 1, "{": 2}
_CLOSE_BRACKET = {")": 0, "]": 1, "}": 2}
_BOUNDARY_PUNCT = frozenset(",.;:!?)'\"”」』】）》〉]}，。！？；：、")
_FULLWIDTH_COMMA = frozenset("，、")
_FULLWIDTH_SENT = frozenset("，。！？；：、")
_SENT_PUNCT_NO_DOT = frozenset("?!;:，。！？；：、")
_GLUED_DELIM = frozenset(":;!?—–)]}")
_HARD_CLAUSE_STOP = frozenset("\r\n;!?—–。！？；")


def _has_non_latin(text):
    return any(ch.isalpha() and ord(ch) >= 0x0370 and not (0x1E00 <= ord(ch) <= 0x1EFF) for ch in text)


def _is_cjk_ja(ch):
    o = ord(ch)
    return (0x3040 <= o <= 0x30FF) or (0x3400 <= o <= 0x4DBF) or (0x4E00 <= o <= 0x9FFF) or (0xF900 <= o <= 0xFAFF)


def _is_version_token(tok):
    stem = tok.rsplit("_", 1)[-1].rsplit("-", 1)[-1]
    return bool(stem and _VERSION_STEM.match(stem))


def _has_sep(tok, bs_only=False):
    return ("\\" in tok) if bs_only else (("/" in tok[1:]) or ("\\" in tok))


def _is_valid_ext(ext):
    return 1 <= len(ext) <= 12 and ext.isascii() and ext.isalnum() and any(ch.isalpha() for ch in ext)


def _is_dotted_ver_clean(clean):
    """Zero-backtracking O(len(clean)) check for dotted version stems (e.g. ``Model.v1.2``, ``Model.v2a``)."""
    parts = clean.split(".")
    if len(parts) < 2 or not parts[0]:
        return False
    if _DOT_VER_EXT.match(parts[-1]):
        return True
    if len(parts) >= 3 and _DOT_VER_NUM.match(parts[-1]):
        i = len(parts) - 2
        while i >= 1 and parts[i].isdigit():
            i -= 1
        return i >= 1 and bool(_DOT_VER_EXT.match(parts[i])) and parts[i][-1].isdigit()
    return False


def _is_abbrev(clean, had_trailing_dot):
    """Reject everyday dotted abbreviations (``i.e.``, ``e.g.``, ``p.m.``, ``U.S.``) as file extensions."""
    if not had_trailing_dot:
        return False
    parts = clean.split(".")
    return len(parts) >= 2 and all(len(p) == 1 and p.isalpha() for p in parts[-2:])


def _check_ext_clean(clean, had_dot, *, allow_abbrev=True):
    """Zero-backtracking pure-Python O(len(clean)) check of a trimmed base string (never recurses)."""
    if not clean or _is_version_token(clean):
        return False
    if allow_abbrev and _is_abbrev(clean, had_dot):
        return False
    if _is_dotted_ver_clean(clean):
        return True
    head, dot, ext = clean.rpartition(".")
    if not dot or not head:
        return False
    if _is_valid_ext(ext):
        return True
    if 1 <= len(ext) <= 6 and ext.isascii() and ext.isdigit():
        head2, dot2, ext2 = head.rpartition(".")
        if dot2 and head2 and _is_valid_ext(ext2):
            return True
    return False


def _match_ext_base(base, *, allow_abbrev=True):
    """Zero-backtracking pure-Python O(len(base)) extension/version matcher. Returns clean end index or ``None``."""
    if not base or _is_version_token(base):
        return None
    # Check glued delimiters (``a.blend:Never``, ``a.blend—never``, ``a.blend)Never``) using disjoint segments: strict O(N).
    end, seg_start, last_dot = len(base), 0, -1
    for idx, ch in enumerate(base):
        if ch in _FULLWIDTH_SENT:
            end = idx
            break
        if ch in _GLUED_DELIM:
            if idx > 0 and last_dot > seg_start and 1 <= idx - last_dot - 1 <= 12:
                if _check_ext_clean(base[seg_start:idx], False, allow_abbrev=False):
                    return idx
            seg_start, last_dot = idx + 1, -1
            continue
        if ch == ".":
            last_dot = idx
    while end > 0 and (base[end - 1] in _BOUNDARY_PUNCT or _has_non_latin(base[end - 1])):
        end -= 1
    if end >= 2 and base[end - 2:end] in ("'s", "\u2019s"):
        end -= 2
    if end <= 0:
        return None
    had_dot = end < len(base) and base[end] == "."
    return end if _check_ext_clean(base[:end], had_dot, allow_abbrev=allow_abbrev) else None


def _has_file_ext(tok):
    sep = max(tok.rfind("/"), tok.rfind("\\"))
    return _match_ext_base(tok[sep + 1:], allow_abbrev=(sep < 0)) is not None


def _update_brackets(piece, counts):
    for ch in piece:
        if ch in _OPEN_BRACKET:
            counts[_OPEN_BRACKET[ch]] += 1
        elif ch in _CLOSE_BRACKET and counts[_CLOSE_BRACKET[ch]] > 0:
            counts[_CLOSE_BRACKET[ch]] -= 1


def _find_closing_quote(text, q, q_pos, line_end):
    if q != "'":
        return text.find(q, q_pos + 1, line_end)
    cur = q_pos + 1
    while (nxt := text.find("'", cur, line_end)) >= 0:
        bs, k = 0, nxt - 1
        while k > q_pos and text[k] == "\\":
            bs, k = bs + 1, k - 1
        if (bs & 1) or (nxt + 1 < line_end and text[nxt + 1].isalnum()):
            cur = nxt + 1
            continue
        return nxt
    return -1


def _is_quoted_root_file(text, start, close):
    if not _QUOTED_ROOT_FILE.fullmatch(text, start, close):
        return False
    inner = text[start:close].strip()
    return bool(inner and _has_file_ext(inner.rsplit(None, 1)[-1]))


def _scrub_quoted_paths(text):
    """Guaranteed O(N) zero-backtracking scrubber for quoted and backticked paths/URIs (LF, CRLF, CR-only, 1-line)."""
    out, pos, n, no_close, nl_end, line_end = [], 0, len(text), {}, -1, -1
    while pos < n and (m := _OPEN_QUOTE.search(text, pos)) is not None:
        q_pos, q = m.start(), m.group(0)
        if no_close.get(q, -1) > q_pos or _QUOTED_QUICK.match(text, q_pos + 1) is None:
            out.append(text[pos:q_pos + 1])
            pos = q_pos + 1
            continue
        if q_pos >= line_end:
            if q_pos >= nl_end:
                nl = text.find("\n", q_pos + 1)
                nl_end = n if nl < 0 else nl
            cr = text.find("\r", q_pos + 1, nl_end)
            line_end = nl_end if cr < 0 else cr
        close = _find_closing_quote(text, q, q_pos, line_end)
        if close < 0:
            no_close[q] = line_end
            out.append(text[pos:q_pos + 1])
            pos = q_pos + 1
        elif _QUOTED_PREFIX.match(text, q_pos + 1, close) or _is_quoted_root_file(text, q_pos + 1, close):
            out.extend((text[pos:q_pos], f" {OMITTED} "))
            pos = close + 1
        else:
            out.append(text[pos:close])
            pos = close
    if pos < n:
        out.append(text[pos:])
    return "".join(out)


def _consume_token(start_i, end_i, tok, brackets, is_ext):
    """Single-pass O(len(tok)) boundary/bracket consumer returning ``(end, scan_pos, sent_end)``."""
    sep_pos = max(tok.rfind("/"), tok.rfind("\\"))
    base = tok[sep_pos + 1:]
    if is_ext and (bm_end := _match_ext_base(base, allow_abbrev=(sep_pos < 0))) is not None:
        ext_end = sep_pos + 1 + bm_end
        _update_brackets(tok[:ext_end], brackets)
        tail = tok[ext_end:]
        k = 0
        while k < len(tail) and tail[k] in _CLOSE_BRACKET and brackets[_CLOSE_BRACKET[tail[k]]] > 0:
            brackets[_CLOSE_BRACKET[tail[k]]] -= 1
            k += 1
        clean_end, rem = start_i + ext_end + k, tail[k:]
        if not rem:
            return clean_end, end_i, False
        if rem == ",":
            return clean_end, end_i, False
        if rem in ("'s", "\u2019s"):
            return clean_end, end_i, False
        return clean_end, clean_end, True
    trim = len(tok)
    bal = [
        brackets[0] + tok.count("(") - tok.count(")"),
        brackets[1] + tok.count("[") - tok.count("]"),
        brackets[2] + tok.count("{") - tok.count("}"),
    ]
    while trim > 0:
        ch = tok[trim - 1]
        if ch in _SENT_PUNCT_NO_DOT:
            trim -= 1
            continue
        if ch in _CLOSE_BRACKET and bal[_CLOSE_BRACKET[ch]] < 0:
            bal[_CLOSE_BRACKET[ch]] += 1
            trim -= 1
            continue
        break
    _update_brackets(tok[:trim], brackets)
    return start_i + trim, start_i + trim, trim < len(tok)


def _is_ambiguous_signal(tok):
    """True when a same-clause token after a rooted path could be a path continuation or second filename."""
    if _URL_TOKEN.match(tok):
        return False
    return _has_file_ext(tok) or tok.count("/") >= 2 or ("\\" in tok)


def _has_clause_signal(text, start, bound, brackets, *, require_sep_only=False):
    """Scan a disjoint clause segment ``[start, bound)`` in O(bound - start) for an ambiguous path/file signal."""
    cur, bal = start, list(brackets)
    while cur < bound:
        ch = text[cur]
        if ch in _HARD_CLAUSE_STOP:
            break
        if ch.isspace():
            cur += 1
            continue
        if ch in ('"', '`'):
            close = text.find(ch, cur + 1, bound)
            if close < 0:
                break
            cur = close + 1
            continue
        m = _CLAUSE_TOK.match(text, cur, bound)
        if m is None:
            break
        tok = m.group(0)
        if tok in ("—", "–") or _NEW_PATH_TOKEN.match(tok):
            if _URL_TOKEN.match(tok):
                cur = m.end()
                continue
            break
        stop_in, last_sep = -1, max(tok.rfind("/"), tok.rfind("\\"))
        for k, c in enumerate(tok):
            if c in _HARD_CLAUSE_STOP and k > last_sep:
                stop_in = k
                break
            if c in _OPEN_BRACKET:
                bal[_OPEN_BRACKET[c]] += 1
            elif c in _CLOSE_BRACKET:
                idx = _CLOSE_BRACKET[c]
                if bal[idx] == 0:
                    stop_in = k
                    break
                bal[idx] -= 1
        piece = tok[:stop_in] if stop_in >= 0 else tok
        if piece:
            if require_sep_only:
                if "/" in piece or "\\" in piece:
                    return True
            elif _is_ambiguous_signal(piece):
                return True
        if stop_in >= 0:
            break
        cur = m.end()
    return False


def _find_clause_end(text, start, line_end, brackets):
    """Single-pass O(len) fail-closed boundary finder for an ambiguous unquoted clause (never aborts mid-clause
    on URLs, second rooted paths, quotes, or glued CJK verbs so prohibitions can never invert)."""
    cur, bal = start, list(brackets)
    last_tok_end = start
    while cur < line_end:
        ch = text[cur]
        if ch in _HARD_CLAUSE_STOP:
            break
        if ch.isspace():
            cur += 1
            continue
        m = _CLAUSE_TOK.match(text, cur, line_end)
        if m is None:
            break
        tok = m.group(0)
        if tok in ("—", "–"):
            break
        stop_in, last_sep = -1, max(tok.rfind("/"), tok.rfind("\\"))
        for k, c in enumerate(tok):
            if c in _HARD_CLAUSE_STOP and k > last_sep:
                stop_in = k
                break
            if c in _OPEN_BRACKET:
                bal[_OPEN_BRACKET[c]] += 1
            elif c in _CLOSE_BRACKET:
                idx = _CLOSE_BRACKET[c]
                if bal[idx] == 0:
                    stop_in = k
                    break
                bal[idx] -= 1
        if stop_in >= 0:
            return m.start() + stop_in
        last_tok_end = m.end()
        cur = m.end()
        # Independent sentence boundary after a completed file extension (e.g. `Secret.blend. Then fix lighting`).
        if tok.endswith(".") and _has_file_ext(tok):
            nxt = cur
            while nxt < line_end and text[nxt].isspace():
                nxt += 1
            if nxt < line_end and (text[nxt].isupper() or _has_non_latin(text[nxt])):
                return last_tok_end - 1
    return last_tok_end


def _is_non_ascii_relative(text, token, m_start, m_end, line_end):
    """True when ``/`` sits inside a non-ASCII 1-slash relative path (e.g. ``Резерв/Original.blend``,
    space-isolated ``原目录/Original.blend``) rather than a CJK verb glued to a rooted path (``打开/原稿.blend``)."""
    if not (token.startswith("/") and not token.startswith("//") and m_start > 0
            and text[m_start - 1].isalnum() and "/" not in token[1:]):
        return False
    prev = text[m_start - 1]
    if _is_cjk_ja(prev):
        # Walk back over the contiguous CJK/JA run immediately before `/`: if it is space-isolated (e.g. `不要覆盖 原目录/Original.blend`),
        # treat 1-slash `原目录/Original.blend` as a relative path unless a 2nd slash path follows.
        run_start = m_start - 1
        while run_start > 0 and _is_cjk_ja(text[run_start - 1]):
            run_start -= 1
        space_isolated = run_start > 0 and text[run_start - 1].isspace()
        if not space_isolated:
            return False
    # For spaced scripts (Cyrillic/Arabic/Latin) or space-isolated CJK: only treat as rooted if a 2nd path token follows.
    if m_end < line_end and text[m_end].isspace() and text[m_end] not in "\r\n":
        nxt_m = _TOK_RE.match(text, m_end, min(line_end, m_end + 512))
        if nxt_m is not None and ("/" in nxt_m.group(1)) and _has_file_ext(nxt_m.group(1)):
            return False
    return True


def _next_seg_bound(text, next_m, line_end):
    """Upper bound of the current unquoted clause slice, strictly O(N) without splitting mid-token slashes."""
    cur_m = next_m
    while cur_m is not None and cur_m.start() < line_end:
        tok_m, s_m, e_m = cur_m.group(0), cur_m.start(), cur_m.end()
        if _is_non_ascii_relative(text, tok_m, s_m, e_m, line_end):
            cur_m = _UNQUOTED_START.search(text, e_m)
            continue
        if tok_m.startswith("/") and not tok_m.startswith("//") and s_m > 0 and (
                text[s_m - 1].isalnum() or text[s_m - 1] in ")]}"):
            return min(line_end, e_m)
        return s_m
    return line_end


def _scrub_unquoted_paths(text):
    """Strict O(N), zero-allowlist scrubber for unquoted paths with disjoint-slice lookahead and fail-closed clauses."""
    out, pos, n, nl_end, line_end = [], 0, len(text), -1, -1
    next_m = _UNQUOTED_START.search(text, 0)
    while next_m is not None:
        match = next_m
        token, m_start, m_end = match.group(0), match.start(), match.end()
        if m_start >= line_end:
            if m_start >= nl_end:
                nl = text.find("\n", m_start)
                nl_end = n if nl < 0 else nl
            cr = text.find("\r", m_start, nl_end)
            line_end = nl_end if cr < 0 else cr
        next_m = _UNQUOTED_START.search(text, m_end)
        if _is_non_ascii_relative(text, token, m_start, m_end, line_end):
            out.append(text[pos:m_end])
            pos = m_end
            continue
        bs_only = ("\\" in token) and ("/" not in token)
        confirmed = not (token.startswith("/") and not token.startswith("//")) or ("/" in token[1:]) or _has_file_ext(token[1:])
        brackets = [0, 0, 0]
        ext_done = confirmed and _has_file_ext(token)
        if confirmed:
            end, scan_pos, sent_end = _consume_token(m_start, m_end, token, brackets, ext_done)
        else:
            end, scan_pos, sent_end = m_end, m_end, False
            _update_brackets(token, brackets)
        # Disjoint upper bound on this line before the next genuine rooted path match (guarantees strict O(N)).
        seg_bound = _next_seg_bound(text, next_m, line_end)
        ambiguous = False
        # Handle extensionless `dir.` followed by a clean sentence (no `/` or `\`) vs `Inc. Team/Secret.blend`.
        if confirmed and not ext_done and not sent_end and token.endswith("."):
            if not _has_clause_signal(text, scan_pos, seg_bound, brackets, require_sep_only=True):
                end, scan_pos, sent_end = end - 1, end - 1, True
        if not sent_end and scan_pos < seg_bound and text[scan_pos] in _FULLWIDTH_COMMA:
            if not ext_done:
                m_fw = _TOK_CONT.match(text, scan_pos + 1, seg_bound)
                if m_fw is not None and ("/" in m_fw.group(0) or "\\" in m_fw.group(0)) and _has_file_ext(m_fw.group(0)):
                    confirmed, ext_done = True, True
                    end, scan_pos, sent_end = _consume_token(m_fw.start(), m_fw.end(), m_fw.group(0), brackets, True)
                elif _has_clause_signal(text, scan_pos + 1, seg_bound, brackets):
                    confirmed, ambiguous, sent_end = True, True, True
                    end = _find_clause_end(text, scan_pos + 1, line_end, brackets)
            elif _has_clause_signal(text, scan_pos + 1, seg_bound, brackets):
                ambiguous, sent_end = True, True
                end = _find_clause_end(text, scan_pos + 1, line_end, brackets)
        while not sent_end and scan_pos < seg_bound and text[scan_pos].isspace() and text[scan_pos] not in "\r\n":
            # Read complete immediate next token (no 512-char mid-token split).
            m0 = _TOK_RE.match(text, scan_pos, seg_bound)
            if m0 is None or _NEW_PATH_TOKEN.match(tok0 := m0.group(1)) or tok0 in ("—", "–"):
                # Even if an immediate token stops or spaces exceed 512 chars, check disjoint slice for trailing path!
                if confirmed and _has_clause_signal(text, scan_pos, seg_bound, brackets):
                    ambiguous = True
                    end = _find_clause_end(text, scan_pos, line_end, brackets)
                break
            if not ext_done:
                # Immediate adjacent path token (`X/My`, `Scene.blend`, `Name/assembly-.../Private/Orchid.blend`).
                s0, e0 = m0.start(1), m0.end(1)
                if _has_sep(tok0, bs_only) and (bs_only or tok0.count("/") >= 2 or _has_file_ext(tok0)):
                    confirmed = True
                    ext_done = _has_file_ext(tok0)
                    end, scan_pos, sent_end = _consume_token(s0, e0, tok0, brackets, ext_done)
                    continue
                if _has_sep(tok0, bs_only):
                    # Single-slash dir token (`X/My`) followed immediately by a filename token (`Scene.blend`).
                    m1 = _TOK_RE.match(text, e0, seg_bound) if (e0 < seg_bound and text[e0].isspace()) else None
                    if m1 is not None and _has_file_ext(m1.group(1)):
                        confirmed = True
                        end, scan_pos, sent_end = _consume_token(s0, e0, tok0, brackets, False)
                        continue
                if confirmed and _has_file_ext(tok0):
                    ext_done = True
                    end, scan_pos, sent_end = _consume_token(s0, e0, tok0, brackets, True)
                    continue
                if _has_clause_signal(text, scan_pos, seg_bound, brackets):
                    confirmed, ambiguous = True, True
                    end = _find_clause_end(text, scan_pos, line_end, brackets)
                break
            # ext_done == True: check entire disjoint clause slice [scan_pos, seg_bound) for ANY ambiguous path/file signal.
            if _has_clause_signal(text, scan_pos, seg_bound, brackets):
                ambiguous = True
                end = _find_clause_end(text, scan_pos, line_end, brackets)
            break
        if not confirmed:
            out.append(text[pos:m_end])
            pos = m_end
            continue
        out.extend((text[pos:m_start], f" {AMBIGUOUS_OMITTED if ambiguous else OMITTED} "))
        pos = end
        # Advance cached ``next_m`` if ``end`` consumed past it (maintains strictly O(N) single pass).
        if next_m is not None and next_m.start() < pos:
            next_m = _UNQUOTED_START.search(text, pos)
    if pos < n:
        out.append(text[pos:])
    return "".join(out)
