/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "testing/testing.h"

#include "BLI_angelo_writers.hh"
#include "BLI_function_ref.hh"
#include "BLI_string.hh"
#include "BLI_threads.hh"

#include "BKE_blender_project.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"

#include "DNA_ID.h"
#include "DNA_scene_types.h"

#include "RNA_access.hh"
#include "RNA_define.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard::tests {

class ConfinementWriterRestoreTest : public testing::Test {
 protected:
  Main *previous_main_ = nullptr;
  bool owns_rna_ = false;
  bool owns_project_ = false;
  const int first_ = chat_handle("b3ca0436-5c65-4d4e-8df4-d6a76e355372");
  const int second_ = chat_handle("fe80ade9-f75a-41ef-b453-efa865872fe6");

  void SetUp() override
  {
    BLI_threadapi_init();
    previous_main_ = G_MAIN;
    G_MAIN = BKE_main_new();
    STRNCPY(G_MAIN->filepath, "/artist/shot.blend");
    if (RNA_struct_find("ID") == nullptr) {
      RNA_init();
      owns_rna_ = true;
    }
  }

  void TearDown() override
  {
    if (owns_project_) {
      BKE_blender_project_clear();
    }
    if (owns_rna_) {
      RNA_exit();
    }
    BKE_main_free(G_MAIN);
    G_MAIN = previous_main_;
  }
};

/* Drive the hooks around the effective store, including changes to the key read by RNA. */
inline void store(const PointerRNA &ptr, const char *property, const FunctionRef<void()> change)
{
  void *edit = script_property_edit_begin(ptr, property, angelo_writers::PropertyEditKind::Store);
  ASSERT_NE(edit, nullptr);
  change();
  script_property_edit_end(edit, ptr, true);
}

struct RenderPath {
  Scene scene{};
  const PointerRNA ptr{&scene.id, RNA_RenderSettings, &scene.r};
  const angelo_writers::Input input{angelo_writers::InputKind::Location,
                                    &scene.id,
                                    &scene.r,
                                    angelo_writers::Property::RenderSettings_filepath};

  explicit RenderPath(const unsigned int uid)
  {
    STRNCPY(scene.id.name, "SCRestore Scene");
    scene.id.session_uid = uid;
    set("//artist.png");
  }

  void set(const char *path)
  {
    STRNCPY(scene.r.pic, path);
  }

  void write(const char *path)
  {
    store(ptr, "filepath", [&] { set(path); });
  }

  int vote() const
  {
    return BPY_angelo_guard_script_setter(&scene.id, input, nullptr);
  }
};

}  // namespace blender::angelo_guard::tests
