/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 *
 * macOS specific implementations for fileops{_c}.cc.
 */

#import <Foundation/Foundation.h>

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"

namespace blender {

int BLI_delete_soft(const char *filepath, const char **r_error_message)
{
  /* Angelo: the trash is a move, past Blender's own file operations: asked of the confinement's gate as every other
   * platform's is (BLI_fileops_gate_refuses_trash). */
  if (BLI_fileops_gate_refuses_trash(filepath)) {
    *r_error_message = "Refused by Angelo's script confinement";
    return -1;
  }
  BLI_assert(!BLI_path_is_rel(filepath));

  @autoreleasepool {
    NSString *pathString = [NSString stringWithUTF8String:filepath];
    NSFileManager *fileManager = [NSFileManager defaultManager];
    NSURL *targetURL = [NSURL fileURLWithPath:pathString];

    BOOL deleteSuccessful = [fileManager trashItemAtURL:targetURL resultingItemURL:nil error:nil];

    if (!deleteSuccessful) {
      *r_error_message = "The Cocoa API call to delete file or directory failed";
    }

    return deleteSuccessful ? 0 : -1;
  }
}

}  // namespace blender
