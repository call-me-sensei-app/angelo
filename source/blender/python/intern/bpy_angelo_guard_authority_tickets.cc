/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The authority's tickets: what a press or key mints, carries and holds
 * (`bpy_angelo_guard_authority_core.hh`). Split from the core (500-line rule) in 2.2.0.
 */

#include <algorithm>
#include <utility>

#include "bpy_angelo_guard_authority_core.hh"

namespace blender::angelo_guard {

void Authority::hold_gesture(const std::string &idname,
                             const std::string &digest,
                             const double now)
{
  if (idname.size() > MAX_TEXT || digest.size() > MAX_TEXT) {
    return;
  }
  std::lock_guard lock(mutex_);
  push_ticket({idname, digest, now, TICKET_SECONDS, true});
}

void Authority::mint(const std::string &idname,
                     const std::string &digest,
                     const double now,
                     const double lasts)
{
  if (idname.size() > MAX_TEXT || digest.size() > MAX_TEXT) {
    return;
  }
  std::lock_guard lock(mutex_);
  push_ticket({idname, digest, now, lasts});
}

void Authority::push_ticket(const Ticket &ticket)
{
  tickets_.push_back(ticket);
  if (tickets_.size() > size_t(MAX_TICKETS)) {
    /* The oldest press goes first; a dialog's ticket waits for its confirm. */
    auto oldest = std::find_if(tickets_.begin(), tickets_.end(), [](const Ticket &t) {
      return t.lasts <= TICKET_SECONDS;
    });
    tickets_.erase(oldest != tickets_.end() ? oldest : tickets_.begin());
  }
}

bool Authority::carry(const std::string &idname,
                      const std::string &from,
                      const std::string &to,
                      const double now,
                      const bool browse)
{
  if (to.size() > MAX_TEXT || !take(idname, from, now)) {
    return false;
  }
  std::lock_guard lock(mutex_);
  push_ticket({idname, to, now, browse ? BROWSE_SECONDS : DIALOG_SECONDS, false, true});
  return true;
}

void Authority::hold_dialog(const std::string &idname,
                            const std::string &to,
                            const double now,
                            const bool browse)
{
  if (idname.size() > MAX_TEXT || to.size() > MAX_TEXT) {
    return;
  }
  std::lock_guard lock(mutex_);
  push_ticket({idname, to, now, browse ? BROWSE_SECONDS : DIALOG_SECONDS, false, true});
}

bool Authority::peek(const std::string &idname, const std::string &digest, const double now)
{
  std::lock_guard lock(mutex_);
  for (const Ticket &ticket : tickets_) {
    if (ticket.idname == idname && ticket.digest == digest && now >= ticket.minted &&
        now - ticket.minted <= ticket.lasts)
    {
      return true;
    }
  }
  return false;
}

bool Authority::take(const std::string &idname, const std::string &digest, const double now)
{
  std::lock_guard lock(mutex_);
  std::erase_if(tickets_, [&](const Ticket &ticket) {
    return now - ticket.minted > ticket.lasts || ticket.minted > now;
  });
  for (auto it = tickets_.begin(); it != tickets_.end(); ++it) {
    if (it->idname == idname && it->digest == digest) {
      tickets_.erase(it);
      return true;
    }
  }
  return false;
}

bool Authority::take_grant(const std::string &idname, const std::string &digest, const double now)
{
  /* Property ("prop.<name>") and deferred action ("deferred.<name>") tickets authorize only their
   * single `take()` consumer — never a full `Scope::PERSON` escalation via `grant()`. */
  if (idname.starts_with("prop.") || idname.starts_with("deferred.")) {
    return false;
  }
  return take(idname, digest, now);
}

}  // namespace blender::angelo_guard
