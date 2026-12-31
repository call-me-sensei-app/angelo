/* SPDX-FileCopyrightText: 2021-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "util/string.h"
#include "util/unique_ptr.h"
#include "util/vector.h"

CCL_NAMESPACE_BEGIN

class Device;
class DeviceInfo;
class Profiler;
class Stats;

bool device_metal_init();
void device_metal_exit();

/* Create/release a persistent MTLCommandQueue for cached GPU OIDN devices. */
void *device_metal_create_oidn_queue(int device_num);
void device_metal_release_oidn_queue(void *queue);

unique_ptr<Device> device_metal_create(const DeviceInfo &info,
                                       Stats &stats,
                                       Profiler &profiler,
                                       bool headless);

void device_metal_info(vector<DeviceInfo> &devices);

string device_metal_capabilities();

CCL_NAMESPACE_END
