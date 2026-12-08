/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* The ownership span of the wrapped-operations runner (BKE_angelo_id_ownership.hh): only the token's holder reads or
 * closes it; who made an ID is recorded once, when its uid is given (in Main or not), and never changed by later Main
 * membership or a renewed uid; departures from Main are recorded; another thread's span is its own; nothing outside
 * a span is recorded at all. */

#include <thread>

#include "testing/testing.h"

#include "BKE_angelo_document_replacement.hh"
#include "BKE_angelo_id_ownership.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_undo_system.hh"

#include "DNA_ID.h"
#include "DNA_material_types.h"
#include "DNA_node_types.h"

namespace blender::bke::tests {

using angelo::IDOwnership;

class AngeloIDOwnershipTest : public BlenderGTestBase {
 protected:
  Main *bmain = nullptr;
  uint64_t token = 0;
  void SetUp() override
  {
    bmain = BKE_main_new();
  }
  void TearDown() override
  {
    angelo::id_ownership_end(token);
    BKE_main_free(bmain);
  }
  void begin()
  {
    token = angelo::id_ownership_begin(bmain);
    ASSERT_NE(token, 0);
  }
  IDOwnership owner(const ID *id) const
  {
    return angelo::id_ownership_lookup(token, id->session_uid);
  }
};

TEST_F(AngeloIDOwnershipTest, nothing_is_recorded_outside_a_span)
{
  EXPECT_FALSE(angelo::id_ownership_active());
  ID *outside = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Outside"));
  begin();
  EXPECT_EQ(owner(outside), IDOwnership::None);
  EXPECT_FALSE(angelo::id_ownership_main_touched(token));
}

TEST_F(AngeloIDOwnershipTest, spans_do_not_nest)
{
  begin();
  EXPECT_EQ(angelo::id_ownership_begin(bmain), 0);
  EXPECT_TRUE(angelo::id_ownership_end(token));
  EXPECT_FALSE(angelo::id_ownership_end(token));
}

TEST_F(AngeloIDOwnershipTest, only_the_token_reads_or_closes_the_span)
{
  begin();
  ID *made = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Made"));
  Vector<uint32_t> departed;
  for (const uint64_t other : {uint64_t(0), token + 1, token - 1, ~token}) {
    EXPECT_EQ(angelo::id_ownership_lookup(other, made->session_uid), IDOwnership::None);
    EXPECT_FALSE(angelo::id_ownership_read_departed(other, departed));
    EXPECT_FALSE(angelo::id_ownership_main_touched(other));
    EXPECT_FALSE(angelo::id_ownership_document_ok(other, bmain));
    EXPECT_FALSE(angelo::id_ownership_owns(other));
    EXPECT_FALSE(angelo::id_ownership_end(other));
  }
  EXPECT_TRUE(angelo::id_ownership_owns(token));
  EXPECT_EQ(owner(made), IDOwnership::Own);
  const uint64_t first = token;
  ASSERT_TRUE(angelo::id_ownership_end(token));
  begin();
  EXPECT_NE(token, first); /* A new span's token is not the last one's. */
  EXPECT_FALSE(angelo::id_ownership_end(first));
}

TEST_F(AngeloIDOwnershipTest, made_and_called_back_at_allocation)
{
  begin();
  ID *own = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Own"));
  ID *handler = nullptr;
  {
    angelo::ScopedIDOwnershipCallback callback;
    EXPECT_TRUE(angelo::id_ownership_in_callback());
    handler = static_cast<ID *>(BKE_id_new(bmain, ID_MA, "Handler"));
  }
  EXPECT_FALSE(angelo::id_ownership_in_callback());
  ID *after = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "After"));
  EXPECT_EQ(owner(own), IDOwnership::Own);
  EXPECT_EQ(owner(after), IDOwnership::Own);
  EXPECT_EQ(owner(handler), IDOwnership::Callback);
  if (const bNodeTree *tree = reinterpret_cast<const Material *>(handler)->nodetree) {
    EXPECT_EQ(owner(&tree->id), IDOwnership::Callback); /* Embedded: recorded with whoever made its owner. */
  }
}

TEST_F(AngeloIDOwnershipTest, an_id_outside_main_keeps_its_maker_when_it_joins_main)
{
  begin();
  ID *loose = static_cast<ID *>(BKE_id_new_nomain(ID_ME, "Loose"));
  EXPECT_EQ(owner(loose), IDOwnership::Own);
  {
    angelo::ScopedIDOwnershipCallback callback; /* Joining Main inside a callback changes nothing. */
    BKE_libblock_management_main_add(bmain, loose);
  }
  EXPECT_EQ(owner(loose), IDOwnership::Own);
  ID *handlers = nullptr;
  {
    angelo::ScopedIDOwnershipCallback callback;
    handlers = static_cast<ID *>(BKE_id_new_nomain(ID_ME, "Handlers"));
  }
  BKE_libblock_management_main_add(bmain, handlers); /* The span's own code adds a callback's ID: still not its. */
  EXPECT_EQ(owner(handlers), IDOwnership::Callback);
}

TEST_F(AngeloIDOwnershipTest, a_pre_existing_id_that_leaves_and_returns_is_never_lost_or_the_spans)
{
  ID *before = static_cast<ID *>(BKE_id_new(bmain, ID_AC, "Before"));
  begin();
  const uint32_t first_uid = before->session_uid;
  BKE_libblock_management_main_remove(bmain, before); /* A Main merge or a transfer: out ... */
  BKE_lib_libblock_session_uid_renew(before);          /* ... given a new uid meanwhile ... */
  BKE_libblock_management_main_add(bmain, before);     /* ... and back in. */
  EXPECT_EQ(owner(before), IDOwnership::Existing);
  Vector<uint32_t> departed;
  ASSERT_TRUE(angelo::id_ownership_read_departed(token, departed));
  /* The departure moved with the uid: readers find it back in the document, never as a loss under the old uid. */
  EXPECT_FALSE(departed.contains(first_uid));
  EXPECT_TRUE(departed.contains(before->session_uid));
  EXPECT_TRUE(angelo::id_ownership_main_touched(token));
}

TEST_F(AngeloIDOwnershipTest, every_departure_is_an_event_even_a_repeat)
{
  ID *back = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Back"));
  begin();
  uint64_t events = 0;
  ASSERT_TRUE(angelo::id_ownership_departure_events(token, events));
  EXPECT_EQ(events, 0);
  BKE_libblock_management_main_remove(bmain, back); /* Leaves ... */
  BKE_libblock_management_main_add(bmain, back);    /* ... and comes back: its uid stays among the departures. */
  ASSERT_TRUE(angelo::id_ownership_departure_events(token, events));
  EXPECT_EQ(events, 1);
  BKE_id_free(bmain, back); /* Freed now: the set of departures does not grow, the count does (r6 S2). */
  int64_t recorded = 0, departed = 0;
  ASSERT_TRUE(angelo::id_ownership_sizes(token, recorded, departed));
  EXPECT_EQ(departed, 1);
  ASSERT_TRUE(angelo::id_ownership_departure_events(token, events));
  EXPECT_EQ(events, 2);
  BKE_main_clear(*bmain); /* The document cleared: an event too. */
  ASSERT_TRUE(angelo::id_ownership_departure_events(token, events));
  EXPECT_EQ(events, 3);
  EXPECT_FALSE(angelo::id_ownership_departure_events(token + 1, events));
}

TEST_F(AngeloIDOwnershipTest, only_the_documents_departures_count)
{
  Main *other = BKE_main_new(); /* A temporary Main (an append, a merge source). */
  ID *elsewhere = static_cast<ID *>(BKE_id_new(other, ID_ME, "Elsewhere"));
  ID *document_id = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Document"));
  const uint32_t document_uid = document_id->session_uid;
  begin();
  BKE_id_free(other, elsewhere); /* Never the document's: not a departure. */
  Vector<uint32_t> departed;
  ASSERT_TRUE(angelo::id_ownership_read_departed(token, departed));
  EXPECT_TRUE(departed.is_empty());
  EXPECT_FALSE(angelo::id_ownership_main_touched(token));
  BKE_id_free(bmain, document_id); /* A real loss. */
  ASSERT_TRUE(angelo::id_ownership_read_departed(token, departed));
  EXPECT_EQ(departed.size(), 1);
  EXPECT_TRUE(departed.contains(document_uid));
  BKE_main_free(other);
}

TEST_F(AngeloIDOwnershipTest, a_cleared_or_replaced_document_cannot_be_accounted)
{
  Main *other = BKE_main_new();
  begin();
  EXPECT_TRUE(angelo::id_ownership_document_ok(token, bmain));
  EXPECT_FALSE(angelo::id_ownership_document_ok(token, other)); /* Another Main is current now (a file read). */
  EXPECT_FALSE(angelo::id_ownership_document_ok(token, nullptr));
  BKE_main_clear(*other); /* Another Main cleared: nothing to do with the span. */
  EXPECT_TRUE(angelo::id_ownership_document_ok(token, bmain));
  BKE_main_clear(*bmain); /* The document cleared as a whole: its frees bypass the per-ID record. */
  EXPECT_FALSE(angelo::id_ownership_document_ok(token, bmain));
  BKE_main_free(other);
}

TEST_F(AngeloIDOwnershipTest, ids_made_outside_main_do_not_touch_the_document)
{
  begin();
  ID *loose = static_cast<ID *>(BKE_id_new_nomain(ID_ME, "Evaluated")); /* An evaluated or temporary copy. */
  EXPECT_FALSE(angelo::id_ownership_main_touched(token)); /* A read does not walk Main for it. */
  int64_t recorded = 0, departed = 0;
  ASSERT_TRUE(angelo::id_ownership_sizes(token, recorded, departed));
  EXPECT_EQ(recorded, 1);
  EXPECT_EQ(departed, 0);
  BKE_libblock_management_main_add(bmain, loose); /* It joins the document: now it does. */
  EXPECT_TRUE(angelo::id_ownership_main_touched(token));
}

TEST_F(AngeloIDOwnershipTest, a_renewed_uid_keeps_the_ids_record)
{
  ID *before = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Before"));
  begin();
  ID *made = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Made"));
  BKE_lib_libblock_session_uid_renew(before); /* Made local, or reused by a file read: still pre-existing. */
  BKE_lib_libblock_session_uid_renew(made);
  EXPECT_EQ(owner(before), IDOwnership::Existing);
  EXPECT_EQ(owner(made), IDOwnership::Own);
}

TEST_F(AngeloIDOwnershipTest, main_frees_and_removals_are_recorded_in_a_span_only)
{
  ID *before = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Before"));
  const uint32_t before_uid = before->session_uid;
  ID *moved = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Moved"));
  ID *outside = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Outside"));
  BKE_id_free(bmain, outside); /* No span: nothing recorded. */
  begin();
  BKE_id_free(bmain, before);
  BKE_libblock_management_main_remove(bmain, moved); /* Out of Main without a free. */
  Vector<uint32_t> departed;
  const bool read = angelo::id_ownership_read_departed(token, departed);
  const uint32_t moved_uid = moved->session_uid;
  BKE_id_free(nullptr, moved); /* Freed whatever the checks below say. */
  ASSERT_TRUE(read);
  EXPECT_EQ(departed.size(), 2);
  EXPECT_TRUE(departed.contains(before_uid));
  EXPECT_TRUE(departed.contains(moved_uid));
}

TEST_F(AngeloIDOwnershipTest, the_sealed_class_is_own_code_outside_callbacks_only)
{
  int sealed_class = 0, nested_class = 0, other_class = 0;
  EXPECT_FALSE(angelo::id_ownership_is_own_class(&sealed_class)); /* No span. */
  begin();
  {
    const angelo::ScopedIDOwnershipOwnClass own(&sealed_class);
    EXPECT_TRUE(angelo::id_ownership_is_own_class(&sealed_class));
    EXPECT_FALSE(angelo::id_ownership_is_own_class(&other_class));
    EXPECT_FALSE(angelo::id_ownership_is_own_class(nullptr));
    {
      const angelo::ScopedIDOwnershipOwnClass nested(&nested_class); /* A nested sealed call. */
      EXPECT_TRUE(angelo::id_ownership_is_own_class(&nested_class));
      EXPECT_FALSE(angelo::id_ownership_is_own_class(&sealed_class));
    }
    EXPECT_TRUE(angelo::id_ownership_is_own_class(&sealed_class)); /* Restored. */
    angelo::ScopedIDOwnershipCallback callback;
    EXPECT_FALSE(angelo::id_ownership_is_own_class(&sealed_class)); /* Reached from inside a callback. */
  }
  EXPECT_FALSE(angelo::id_ownership_is_own_class(&sealed_class)); /* The dispatch ended. */
}

TEST_F(AngeloIDOwnershipTest, another_threads_span_is_its_own)
{
  begin();
  bool other_active = true;
  uint64_t other_token = 0;
  std::thread worker([&]() {
    other_active = angelo::id_ownership_active(); /* This thread's span is not that thread's. */
    angelo::id_ownership_note_created(12345, true);
    other_token = angelo::id_ownership_begin(nullptr);
    angelo::id_ownership_end(other_token);
  });
  worker.join();
  EXPECT_FALSE(other_active);
  EXPECT_NE(other_token, 0);
  EXPECT_EQ(angelo::id_ownership_lookup(token, 12345), IDOwnership::None);
  EXPECT_TRUE(angelo::id_ownership_owns(token));
}

TEST_F(AngeloIDOwnershipTest, only_the_main_thread_reaps_an_abandoned_owner)
{
  begin();
  angelo::id_ownership_abandon(token); /* Its owner died on another thread (the binding's capsule). */
  uint64_t other_token = 0;
  std::thread worker([&]() {
    other_token = angelo::id_ownership_begin(nullptr); /* A worker's own span must not consume the main queue. */
    angelo::id_ownership_end(other_token);
  });
  worker.join();
  EXPECT_NE(other_token, 0);
  EXPECT_TRUE(angelo::id_ownership_owns(token)); /* Still queued, still open. */
  angelo::id_ownership_reap_abandoned();         /* The main thread ends it. */
  EXPECT_FALSE(angelo::id_ownership_owns(token));
  token = 0;
}

TEST_F(AngeloIDOwnershipTest, no_span_opens_while_the_document_is_replaced)
{
  {
    const blender::bke::ScopedDocumentReplacement replacing; /* An admitted file read or undo step is running. */
    EXPECT_EQ(angelo::id_ownership_begin(bmain), 0);        /* Its pre handlers cannot start holding it. */
  }
  begin(); /* Once it has ended, a span opens as before. */
  EXPECT_NE(token, 0);
}

TEST_F(AngeloIDOwnershipTest, undo_is_refused_in_a_span)
{
  UndoStack *stack = BKE_undosys_stack_create();
  begin();
  /* Refused before the stack or the target is looked at: the running operation holds the document. */
  EXPECT_FALSE(BKE_undosys_step_load_data_ex(stack, nullptr, nullptr, nullptr, false));
  ASSERT_TRUE(angelo::id_ownership_end(token));
  BKE_undosys_stack_destroy(stack);
}

TEST_F(AngeloIDOwnershipTest, end_clears_the_span)
{
  begin();
  ID *made = static_cast<ID *>(BKE_id_new(bmain, ID_ME, "Made"));
  EXPECT_TRUE(angelo::id_ownership_main_touched(token));
  ASSERT_TRUE(angelo::id_ownership_end(token));
  begin();
  EXPECT_FALSE(angelo::id_ownership_main_touched(token));
  EXPECT_EQ(owner(made), IDOwnership::None);
}

}  // namespace blender::bke::tests
